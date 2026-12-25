---
title: DataCopy 与 DataCopyPad 的 32B 对齐陷阱：尾块丢字节、崩溃签名与修复写法
summary: 裸 DataCopy 的搬运量按 32B 块向下取整，尾字节被丢或报 ERR99999；DataCopyPad 只放宽长度语义，源地址与多块 dst 基址仍须 32B 对齐，否则硬件 fault。按现象查对齐算式分流，再按非对齐搬运配方改写。
use_when:
  - 32B 倍数 shape 全过、非对齐 shape 尾部元素被写成 0
  - 流同步失败且无 kernel 报错，plog 出现 errcode 80 或 ERR99999
  - 多块 DataCopyPad 上板即报 vector core exception
  - 想把非对齐行宽的 GM 紧凑行直接搬进 UB，去掉 host 侧 pad 加切片
platforms: [950, a2]
exec_model: [simd]
scope: [kernel]
tags: [domain/data-movement, symptom/device-error, symptom/wrong-result, mechanism/dma-alignment, mechanism/address-space, technique/align-tile, api/DataCopy, api/DataCopyPad, api/DataCopyExtParams, api/DataCopyPadExtParams, error/507035, error/ERR99999]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/datacopy_32.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/datacopy_gm_to_ub_non_32b_aligned_silent_zero.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/datacopy_chunk_32b_err99999.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/b16_datacopypad_ub_gm_32b_fault.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/datacopypad_dst_32b.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/datacopypad_localtensor.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/datacopypad_input_dtype_align_507035.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p25_datacopy_pad_alignment.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_a3/unaligned_datadcopypad_direct.md
---

# DataCopy 与 DataCopyPad 的 32B 对齐陷阱：尾块丢字节、崩溃签名与修复写法

## 适用条件

- 在 UB 与 GM 之间用 `DataCopy` 或 `DataCopyPad` 搬运、且搬运量或地址可能非 32B 对齐时使用；覆盖尾块丢字节、静默全零、硬件 fault、多块基址、padding 宽度与编译期类型六类问题。
- 实测平台：A2（Ascend 910B3，CANN 9.0.0 的尾块丢字节、9.2.0 的多块 dst 基址）与 950（CANN 9.0.0-beta.2 到 9.2.0 的 ERR99999、b16 fault、errcode 80、padding 宽度）。非对齐行宽直传策略的上游记录标为 a3，其验收实测写的是 Ascend 910B3，平台归属存疑，按 A2 结论参考。
- 不覆盖 NDDMA 多维搬运的 stride 约束、Cube 通路与 GM 到 GM 直搬；`op_kernel` 内的 UB 到 UB 探针拷贝要求 32B 对齐源，`DataCopyPad` 无 UB 到 UB 重载。

## 要点

**先按现象分流。**

| 现象 | 核对算式 | 成因 |
| --- | --- | --- |
| 尾部若干元素被写 0，其余逐位一致 | mismatch 数 = count − floor(count×sizeof(T)/32)×32/sizeof(T) | 裸 `DataCopy` 按 32B 块向下取整，尾字节不搬运（A2 实测） |
| 统计输出几乎全零，用例按 C 的对齐性质分流 | C×sizeof(dtype) % 32 非 0 且 GM→UB 用裸 `DataCopy` | 搬运不生效，UB 留初始化零（950 实测） |
| UB→GM 报 `ERR99999 UNKNOWN application exception` | 尾 chunk 元素数×sizeof(T) 非 32B 倍数 | 同一向下取整机制，写方向显式报错（950 实测） |
| 流同步失败、无任何 kernel 报错或 plog 报 errcode 80 | b16 的 UB→GM、UB→UB 源地址字节偏移 % 32 非 0 | 硬件 fault；CANN 9.0.0-beta.2 曾完全静默 |
| 多块 `DataCopyPad` 上板即报 vector core exception | blockCount>1 且某块 dst 基址 % 32 非 0 | 每块 dst 基址必须 32B 对齐（A2、950 实测） |
| 单个小边界用例稳定 507035 | dstStride 或 rightPadding 代入了计算 dtype 的对齐宽度 | 搬运块边界只取决于输入 dtype（950 实测） |
| 编译报 `no matching function for call to 'DataCopyPad'` | `LocalTensor<E>` 模板实参与对端 `GlobalTensor<E>` 元素类型不一致 | 强类型无隐式转换，编译期问题 |

崩溃类先读 plog 的 errcode 再动手：80 是 MTE 非原子指令地址未对齐，340 是向量单元访 UB 未对齐，95 是 MTE DDR 越界，三者根因不同。

**规则一：搬运量非 32B 倍数一律用 `DataCopyPad`。** 裸 `DataCopy(ub, gm, count)` 要求 `count*sizeof(T)` 为 32B 倍数，不满足时向下取整。GM→UB 与 UB→GM 的替换写法：

```cpp
AscendC::DataCopyExtParams ep;
ep.blockCount = 1;
ep.blockLen = static_cast<uint32_t>(C * sizeof(float));  // 字节数，非元素数
ep.srcStride = 0;
ep.dstStride = 0;
AscendC::DataCopyPadExtParams<float> padIn;
AscendC::DataCopyPad(buf[0].Get<float>(), gmIn[0], ep, padIn);   // GM→UB
AscendC::DataCopyPad(gmOut[0], buf[0].Get<float>(), ep);         // UB→GM，无需 padIn
```

**规则二：padding 与行距只认输入 dtype。** 32B 块对齐的搬运边界是 `CeilAlign(E*sizeof(输入dtype), 32)`；把被 k=E 规则抬高过的计算侧对齐宽度复用到 `rightPadding` 或 `dstStride` 上，行距会与真实布局错位。输入搬运单独算一个对齐宽度，并以恒等式自检：

```cpp
EAlignInput = CeilAlign(E, 32 / sizeof(输入dtype));
// 不变量：EAlignInput * sizeof(输入dtype) == CeilAlign(E * sizeof(输入dtype), 32)
copyXParams.dstStride = (行步长字节 - EAlignInput * sizeof(输入dtype)) / 32;
DataCopyPadExtParams<D_T_X> padX(true, 0, (uint8_t)(EAlignInput - E), 0);
```

实测反例：E=1 的 fp16 用例，行步长 128B 而错误公式算出 96B，稳定 507035；分离 EAlignInput 后该用例转 PASS。`rightPadding` 是 uint8_t 字段，单行补零最多 255 字节。补零数据参与后续计算前确认算法安全：ReduceSum 类补零安全，ReduceMax 类会被零污染。

**规则三：b16 的 UB→GM 源地址必须 32B 对齐，blockLen 可以不对齐。** fp16/bf16 对齐元素数是 16（fp32 为 8）。心算每个拷出点的 `源偏移×sizeof(T) % 32`，凡是按输出内部边界（如 3H）分段的偏移，默认它不是 32B 倍数。实测 D=2 的 fp32 用例 blockLen=4B 可过，约束只在源地址；但早期的实验对该结论有矛盾证据，工程上按"源必须对齐、blockLen 尽量对齐"双约束处理。治本路线两条：

- 切分因子整除输出边界：chunk 不跨界，拷出源恒在缓冲头（天然对齐）。用自 cap 递减找最大因数，不用 gcd（会退化到 1）。
- 逐行拷出时用补齐行距：`paddedH = AlignUp(H, 16)`，每行源偏移 `row × paddedH × sizeof(T)` 恒为 32B 倍数，`blockLen = H×sizeof(T)` 任意字节。flat 紧排布局的指纹是大行宽用例全过、小行宽用例全报 507035。

已实测无效的修法不要重复：scratch 中转（UB→UB 同样要求对齐源，仍崩）；`CeilAlign` blockLen 多写 GM（padding 落入相邻 chunk 形成写写竞态，实测一路输出 mare=1.000e+00）；FloorAlign 截短长度（丢尾元素）；指望 `isPad=true` 修对齐（errcode 80 原样复发，`isPad` 只启用填充机制，不放宽地址）。

**规则四：多块 `DataCopyPad` 的每块 dst 基址都要 32B 对齐。** 块基址随前块长度累积，head 块写非对齐字节长度后，middle 块基址落在 `firstLen×sizeof(T)` 处，非 32B 倍数即崩。让 UB 布局按 `alignUpS = AlignUp(slice×es, 32)/es` 步长重排，块基址即块序号乘 32B 上取整步长。910B2 对照实测：UB 起点偏移 4、8、16B 报 507035，偏移 0 或 32B 可过；数据按 32B 行距落位，按紧排行距核对 63/64 行失配。随机索引的逐元素 gather 不适用布局重排，改经固定 32B 对齐中转缓冲做 MTE2 加 MTE3 双段搬运（性能代价大，正确性优先）。

**规则五：非对齐行宽在 kernel 内直传。** 行并行 kernel 遇到非 32B 对齐行宽时，常见做法是 host 侧 `F.pad` 全量拷贝加输出切片，代价占端到端 40% 到 70%。改 kernel 直传：tiling 增加 GM 行步长 `rowStride`，`blockLen = rowStride×元素字节数` 直接搬真实行字节，UB 内尾部补齐；统计只算有效列，store 只写真实字节；已对齐 shape 走 `rowStride == hiddenPad ? DataCopy : DataCopyPad` 分支保持零开销。实测（fp32，100 列 1024 行）96.4 微秒降到 25.1 微秒，对齐用例零退化。约束：`DataCopyPad` 单块 blockLen 上限 64KB，超大行宽分块；tiled 多遍扫描与非对齐 stride 组合会行内错位，须显式拒绝。

**编译期类型检查。** `LocalTensor<E>` 是强模板类型，E 不同的实参无隐式转换；同一 DMA 调用里字节模式缓冲（`AllocTensor<int8_t>()`）与 typed 队列（`LocalTensor<T>`）混用，全部重载 not viable。`GlobalTensor<T>` 按元素偏移索引，不乘 sizeof。

## 验证与边界

- 尾块丢字节（A2，910B3，CANN 9.0.0）：dim0=100 half 只丢 index 96 到 99 共 4 元素，首 mismatch = floor(200/32)×32/2，非对齐 shape（100/1000/1/513/1025）全失败、32B 倍数 shape 全过。
- 静默全零与 ERR99999（950，CANN 9.0.0-beta.2 与 9.1.0）：C=64 过、C=3/C=1 全零；bool 尾部 55 元素写方向报 ERR99999，替换后扩展精度通过。
- b16 fault（950）：9.0.0-beta.2 无任何报错仅流同步失败；9.2.0 给出 `errcode:(80) errorStr: The MTE non-atomic instruction address is not aligned. subErrType: 0x4`。release 构建无参数校验（校验仅 CPU_DEBUG 下编译）、无 OOM trap，静默是常态。
- 多块 dst 基址（A2，910B3，CANN 9.2.0）：fp16 偏移 1638 余 6、fp32 偏移 3276 余 12，与崩溃一一对应；950 由 gather 变体实测复现。
- 多 burst 形态（blockCount=3 加 srcStride）对非对齐 blockLen 稳定工作的对照观测来自 base kernel；"blockLen 不受约束"的机制级说明未读到实现文档，换版本先复测。
- 修复路线的适用前提：切分因子整除边界要求输出边界与总量有倍数关系；padded 行距要求 UB 预算能容纳补齐后的行宽。两条路线的成对性能对比未测。
- a3 未实测；多行平面缓冲 MTE2 目的基址的对齐要求只有行为级证据（布局翻转后 507035 消失）。

## 来源与关联

- 来源：datacopy_32.md、datacopy_gm_to_ub_non_32b_aligned_silent_zero.md（`ops/ascendc/runbooks/precision/`），datacopy_chunk_32b_err99999.md、b16_datacopypad_ub_gm_32b_fault.md、datacopypad_dst_32b.md、datacopypad_localtensor.md（`ops/ascendc/runbooks/compilation/`），datacopypad_input_dtype_align_507035.md（`ops/ascendc/runbooks/precision/`），p25_datacopy_pad_alignment.md（`contrib/ascendc/optimizations/evolution_strategies/cards/`），unaligned_datadcopypad_direct.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_a3/`），共同支持判别表与五条规则。
- stride 单位与尾块上取整的更多边界见 [DataCopyExtParams 的 stride 单位与尾块取整](datacopyextparams-stride-tail-round.md)。
- CopyIn 小输入的 32B DMA 越界见[DataCopyPad CopyIn 小输入时 32B DMA 越界](../../debugging/runtime-faults/err-507035-datacopypad-overrun.md)。
- 950 上 DMA 最小 32B 粒度的标量搬运静默失败见 [950 DMA 最小粒度](dma-32b-minimum-granularity.md)。
- 310P 没有 DataCopyPad 的替代决策见 [310P DataCopyPad 替代](datacopypad-fallback-replacement.md)。
