---
title: Gather 按 256B 整条读 offset：offset buffer 小于 256B 会越界并报 507035
summary: 950 上 Gather Level 2 按 256B 向量寄存器为单位加载 offset 张量。offset buffer 按实际 count 精确分配（D=4 只分 32B）时读越界，垃圾索引让源访问越界，aivec 异常 340，流同步报 507035。小规模重排改用 GetValue/SetValue，坚持用 Gather 则 buffer 分到 256B 以上并清零 padding。
use_when:
  - UB 内用 Gather 做偶奇重排或按索引抽取，offset 索引数组按 count 乘 4 字节精确分配
  - interleaved 小 D 用例流同步全部报 507035，D 不小于 64 的用例却不崩
  - plog 里 507035 对应 aivec 异常，error code = 340
platforms: [950]
exec_model: [simd]
scope: [kernel]
tags: [domain/data-movement, symptom/device-error, symptom/oob, mechanism/dma-alignment, mechanism/uninitialized-memory, technique/align-tile, api/Gather, api/GetValue, api/SetValue, tool/plog, error/507035, error/340]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/507035_gather_l2_offset_overread.md
---

# Gather 按 256B 整条读 offset：offset buffer 小于 256B 会越界并报 507035

## 适用条件

- Ascend 950（dav_3510），CANN 9.1.0 上实测。涉及 Gather Level 2 的 count 模式：`Gather(dst, src, srcOffset, srcBaseOffset, count)`，srcOffset 是 uint32 数组。
- 256B 阈值来自 `GetVecLen()`，只对 dav_3510 实测；其他架构的向量寄存器宽度不同，阈值按目标架构重取，未验证。
- B16、B64 类型的 Gather 实现分支未逐一核对，按机制推断同样受向量寄存器宽度约束；不覆盖 GM 侧的 Gather 场景。

## 要点

**先看失败集的分区形态。** 一个 RoPE 类算子的实测：interleaved 小 D 用例全部流同步失败 507035（D=4、8、28，offset buffer 只有 32B、32B、128B），offset buffer 不小于 256B 的用例（D=64、128、1024）不崩。失败按 offset buffer 是否满 256B 一刀切开时，先量 offset buffer 的字节数，再查 plog：

```
there is an aivec error exception, core id is 0, error code = 340, ... vec error info: 0x410028180031090e
```

**根因：LoadAlign 无条件读满一条向量。** 实现里每轮 repeat 按整条 256B 加载 offset，与 count 无关：

```cpp
uint32_t u32OffsetRepeatCount = GetVecLen() / sizeof(uint32_t);   // 64
uint16_t repeatTime = CeilDivision(count, dstRepeatCount);
for (uint16_t i = 0; i < repeatTime; ++i) {
    Reg::LoadAlign(offsetReg, srcOffsetLocal + i * u32OffsetRepeatCount);  // 每次读满 256B
    // ShiftRights 除以 sizeof(T) 后交给 Reg::Gather 按索引读 src
}
```

offset buffer 按实际 count 分配（如 `AlignToBlock(D * sizeof(uint32_t))` 得 32B）时，越界读最多 224B 的 UB 内容，读出垃圾索引；垃圾索引交给 Gather 访问 src 才触发源越界。所以越界读未必立刻报错，崩溃点在 Gather 这一步。

**顺带核对 offset 的单位。** srcOffset 与 srcBaseOffset 的语义都是字节偏移，实现内部先右移除以 sizeof(T) 再当元素索引用。索引数组要填字节地址（第 i 个元素填 `i * sizeof(T)`）。按元素索引填（`SetValue(i, 2 * i)`）与语义不符，修正成字节偏移后 D=1024 用例转正确。

**处理一：小规模重排换 GetValue/SetValue。** D 在几百以内的行级重排，标量重排的开销可以接受，且对缓冲布局没有任何约束。实测重写后原 507035 用例全部 PASS（MERE=0.00e+00，最大 262144 elems）：

```cpp
__aicore__ inline void ReorganizeInputToHalf(
    const LocalTensor<COMPUTE_T>& src, LocalTensor<COMPUTE_T>& dst)
{
    uint32_t alignedHalfD = AlignToElems(halfD_);
    for (uint32_t i = 0; i < halfD_; i++) {           // interleaved：偶奇分离
        COMPUTE_T v0 = src.GetValue(2 * i);
        COMPUTE_T v1 = src.GetValue(2 * i + 1);
        dst.SetValue(i, v0);
        dst.SetValue(alignedHalfD + i, v1);
    }
}
```

输出侧的反向重排与之对称。放弃 Gather 的理由：把 buffer 撑到 256B 只堵住越界读这一条路，256B 常量与向量寄存器宽度耦合，跨架构可能变化。

**处理二：坚持用 Gather 时的缓冲约束。** offset buffer 至少分配 256B（一条向量寄存器），并把 padding 区的索引显式置 0，让越界读到的索引仍然合法。这条约束来自机制推导，未独立验证，采用前先在小用例上确认。

## 验证与边界

- 失败分区、plog 报文、SetValue 重写后的转 PASS 均在 Ascend950PR、CANN 9.1.0 实测。重写后整套 ST 为 12/15，3 个 BF16 用例因独立的 CAST_NONE 问题失败，与本卡无关。
- 越界读到垃圾索引再到源越界的中间环节是机制推导，与失败集分区完全吻合，但未做单变量隔离实验；error 340 的 vec error info 寄存器逐位语义未解码。
- 按元素索引填 srcOffset 的坏实践有实测佐证：改成字节偏移后 D=1024 用例由错值转正确。
- SetValue 是标量访存，大 D 高频重排的性能代价未测量，性能敏感场景需自行成对对比。strided DataCopyPad 做偶奇分离在 arch35 上被设计文档标注为风险项，不建议作为替代路线。
- 该 507035 曾被并行怀疑为 DataCopyParams 单位、UB 对齐、GM 越界、blockLen 对齐等问题，逐一修改均无效，最终由头文件实现级分析确认根因；向量操作数非对齐是该算子上的另一个独立真因。

## 来源与关联

- 来源：507035_gather_l2_offset_overread.md（`ops/ascendc/runbooks/compilation/`），支持失败分区、LoadAlign 根因、offset 字节语义与 SetValue 替代配方。
- 同算子上另一个独立真因（向量 API 基址与源切片的 32B 对齐）见 [向量 API 的基址与源切片须 32B 对齐](err-507035-vector-32b-align.md)；507035 与 errcode 340 的 plog 初判见 [507035 向量核异常排查](err-507035-plog-triage.md)；BF16 用例的 CAST_NONE 问题见 [Cast 的舍入模式与半值处理](../../precision/conversion-and-rounding/cast-rounding-rint-round.md)。
