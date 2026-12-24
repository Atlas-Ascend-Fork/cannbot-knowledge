---
type: Runbook
title: 同址 MTE3 写无程序序 → skip-mask
description: 310B 上对同一 GM 地址的多次 MTE3 DataCopy 不保证程序序，last-write-wins 失效；改用 host 反向扫描生成
  skip 掩码，使每个地址至多写一次。
tags:
- task.debugging
- topic.data_movement
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T06:12:54Z'
platforms:
- 310b
---

# 同址 MTE3 写无程序序 → skip-mask

## 现象

全量 50 个 JSON 用例通过后，补充的 `test_duplicate_index_last_write_wins` 在 `dup_pa` 上失败（其余 Norm/PA_NZ 重复用例通过）：

```
test_precision.py::test_duplicate_index_last_write_wins FAILED
AssertionError: assert False
```

`k_cache` matched_ratio=0.875，`first_bad` 位于重复目标 `idx=2`。该用例 index 为 `[0,0,1,1,2,2,3,3]`，参考语义是
同 index 后者覆盖（idx2 的最后一个写者是 row5）；实测该位置保留的是前一个写者 row4 的 k_embed。

## 适用场景

- 工程形态：raw-launch AscendC kernel，按行用 `DataCopy`（MTE3）向 GM cache 做 scatter，目标地址由运行时 index 决定。
- 平台：Ascend310B1 / dav-m300 / DAV_3002 + CANN 8.5.1，实机验证。
- 粒度：多行 scatter 到同一 GM 地址的写序语义。
- 路线：`recommended_fastpath`（skip-mask 对唯一 index 零开销）。
- 不适用：目标地址天然唯一（如 index 为 arange）时不会触发；但接口仍应接受重复 index。

## 根因

310B 上同一 GM 地址被多次 MTE3 `DataCopy` 写入时，写入**不保证按程序序生效**（本卡实证为多核 blockDim=4 场景，单核写序未单独验证）——本用例中后写的 row5 被先写的
row4 覆盖：残留值与**该位置的 golden（最后写者 row5 的期望值）**逐元素最大差 4.6598，恰好等于 row4-vs-row5 k_embed
的最大差 4.6598；而残留值与 row4 的差仅约 `8e-4`（fp16 往返）。这证明“最后一个写者的值没有落地”，而不是计算错误。
进一步给仅加 `PipeBarrier<PIPE_ALL>` 的中间版本做 bd=4 诊断复跑，
该位置仍保留 row4（vsgold=4.66），说明**基于写序/屏障的串行化不足以提供确定性保证**。
因此必须消除“同址多写”本身，而不是给写排屏障。

## 解决配方

改写前（每行直接 scatter，无去重；同 index 依赖 MTE3 写序）：

```cpp
for (uint32_t rr = 0; rr < t; ++rr) {
    ScatterRow(my_start_ + r + rr, vout[rr * RMS], kout[rr * ROPE]);
}
...
__aicore__ inline void ScatterRow(uint32_t g, const LocalTensor<T>& vsrc,
                                  const LocalTensor<T>& ksrc) {
    uint32_t b = g / (N_ * S_); ...
    DataCopy(kc_global_[pos * kc_dk_], ksrc, ROPE);
    DataCopy(ck_global_[pos * ck_dv_], vsrc, RMS);
}
```

改写后（binding 反向扫描 index，除“最后写者”外全部标 skip；kernel 对 skip 行直接返回）：

```cpp
// host: 反向扫描，key 由 mode + (b,n,idx) 编码；同一 key 只保留最后写者
for (int64_t gg = (int64_t)rows - 1; gg >= 0; --gg) {
    uint32_t g = (uint32_t)gg;
    ... // 按 mode 计算目标 key（Norm 含 b,n；PA 含 idx,n；NZ/BLK 含 cb,t）
    if (!seen.insert(key).second) skipv[g] = 1;   // 非最后写者 -> skip
}
const uint32_t has_skip_u = has_skip ? 1u : 0u;
uint8_t* skip_ptr = has_skip ? gm(skip_npu) : gm(kc_out);   // 无重复时走 kc 指针，不额外分配
```

```cpp
// kernel: 每个地址至多被写一次，彻底不依赖 MTE3 写序
__aicore__ inline void ScatterRow(uint32_t g, ...) {
    if (has_skip_ != 0u && skip_global_.GetValue(g) != 0u) return;
    uint32_t b = g / (N_ * S_); ...
}
```

## 设计决策

- 选择“每地址至多写一次”而不是“串行化写序”：屏障方案在 bd=4 下仍非确定，且每行一个 `PipeBarrier<PIPE_ALL>` 会拖慢大 case。
- skip 掩码由 host 计算：只用 index 决定“谁是最后写者”，不做任何算子数学；`index.to(kCPU).contiguous()` 的 D2H 同步不计入 msprof 的 kernel Task_Duration。
- 唯一 index（官方/派生输入）时 `has_skip=0`，kernel 只多一次 `has_skip_ != 0` 分支，性能路径无额外搬运。
- 掩码张量在绑定的当前 stream 上上传，与 kernel 同流，保证可见性；`skip_ptr` 在无掩码时复用 `kc_out` 指针，避免 null `SetGlobalBuffer`。

## 系统信息

- 平台：Ascend310B1 / dav-m300 / DAV_3002；CANN 8.5.1；torch_npu 2.9.0。
- 工程：raw launch，`GlobalTensor<uint8_t>` 逐行 `GetValue`。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 诊断脚本（dup_pa，重复 index）：skip 生效后 bd=1 的 pos0/1/2/3 分别对应最后写者 src1/src3/src5/src7，`vsgold≈0`。来源平台：310b；证据等级：tool_observed。
- 同一诊断在仅 `PipeBarrier<PIPE_ALL>` 的中间版本上 bd=4 仍出现 `pos2:src4 ... vsgold=4.66`（负结果，证明屏障不足）。来源平台：310b；证据等级：tool_observed。
- skip-mask key 逻辑对 6 种 mode + 重复/负/越界索引 + JSON 采样本地对拍 `VALID_SKIP2 PASS 18/18`。来源平台：310b（本地 CPU 对拍逻辑）；证据等级：tool_observed。
- 最终 pytest：`test_duplicate_index_last_write_wins PASSED`，精度汇总 **176/176 PASS**。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 未决项：无（根因已由“残留值 == 前写者值”与屏障负结果共同闭合）。
- 本卡只覆盖“同一 kernel call 内、同一 GM 地址多写”的场景；跨 kernel/跨 stream 的写序不在验证范围。
- skip-mask 的 key 编码必须与 kernel 的目标地址公式逐 mode 一致（Norm 含 b、PA 含 idx*N+n、NZ/BLK 含 cb*N*block+t）；公式不一致会误 skip 或漏 skip。
- host 反向扫描假设 `rows` 可一次读入（本算子行数上限内）；超大 index 会增加 host 侧 D2H 与内存。

## 坏实践

- 不要用“让重复 index 的最后一个写者恰好是最后一行”来构造测试通过（例如只测相邻重复对）：这只验证了特定顺序，不能证明一般 last-write-wins。
- 不要靠 `PipeBarrier<PIPE_ALL>` 逐行串行化来“保证”同址写序：实测仍非确定，且大 case 性能受损。
- 不要把重复索引用例删掉或标 SKIP；契约明确要求后者覆盖语义。

## 误诊

- 第一版修复根据 `dup_norm` 通过就推断“MTE3 写序是保序的，只是 PA 的 1D index 有问题”，进而加了 host 重复检测 + blockDim=1 + 每行 `PipeBarrier<PIPE_ALL>`；诊断脚本在 bd=4 复跑仍复现 stale，才否定了“屏障能保证写序”的假设。
- 诊断脚本对 PA_NZ 的“源行”读数无效：NZ 布局下 `cache[cb,t]` 的前 64 个元素是跨 t 的分块拼接，不是一行 k；据此曾误判 PA_NZ 也在错，实际该模式的 diag 读数不可解释，应以 BNSD 模式的 diag 为准。

