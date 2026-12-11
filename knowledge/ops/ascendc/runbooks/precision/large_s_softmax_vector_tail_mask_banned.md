---
type: "Runbook"
title: "大 S softmax 自研向量 mask 状态相关错掩"
description: "S≥8192 时 Compare/Select 与 clamp 两种自研 64-lane mask 都出现交替 0/0.03125 错掩；回退 limit+Duplicate。"
tags: [task.debugging, topic.implementation.masking, topic.precision]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: [310p]
---
# 大 S softmax 自研向量 mask 状态相关错掩
## 现象

在 Ascend310P3（dav-m200，CANN 9.0.0）上把 `sla_softmax` 的 tiled 路径改成多行批处理后，mask 仍是原来的「每 query block 读一次 `limit`，对尾部 `nLanes-limit` 个 lane 做 `Duplicate(kMaskNeg)`」。为了让热循环完全没有标量读回，尝试把尾段 mask 改成 64-lane 的自研向量 mask，结果在大 S 上出现状态相关的错掩：

- 直测 S=12288、rows=512、blkq=64 时，`invalid-lane max |p| = 3.125e-02`，行尾呈交替模式：
  `p tail[12218:] = [0,0,0,0,0,0,0,0.03125,0,0.03125,...,0,0.03125]`；
- 参考同位置是小值（0/1e-5/0.00352 等），行和仍恰好为 1.0，说明 max/denom 一致、只有部分 lane 被错误置零/未置零；
- 失败与 S 相关：S=64/640/6976 正常，S=11008/12288 失败；甚至 `limit=S`（理论无需 mask）的行也出现交替模式。
- 两种自研实现（Compare/Select 与 elementwise clamp）都复现同一签名；streaming 路径（S=24704/13056）在修复 mask 后也全部恢复。

## 适用场景

- 工程形态：kernel 直调（Ascend C 自定义 softmax kernel）。
- API 路径：`Compare`/`Select`（tensor-tensor 与 scalar 模式）、`Duplicate`、`Gather`、`CreateVecIndex`、`SoftMax` 前的掩码段。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：same_operator（SlaFwd 的 softmax 尾段 mask）；「大 S 尾段不要用自研 64-lane 向量 mask」可迁移到同类 softmax。
- 路线优先级：banned（自研向量 mask 路线；保留现有 proven 的 `limit+Duplicate` 作为回退，不是对该路线的修复）。
- 不适用/未验证：小 S（≤6976）下两种向量 mask 在本 trace 未失败，但也没有收益证据。

## 根因

在这个 SoC/CANN 组合上，对 64-lane 尾段做 `Compare`+`Select`（或 clamp 算术 mask）会在某些大 S 形状下产生状态相关的结果：错误呈「每隔一个 lane」的交替模式，且与 `limit` 无关（连 `limit=S` 的行也被污染）。可复现的观察是 `CreateVecIndex` 首块用标量 `SetValue` + S_V 标志、`Compare` 的 mask 写入/`Select` 的 cmp-mask 读取之间存在未定行为；也可能是 64-lane 向量 op 在该语境下与 `SoftMax`/`Gather` 的 mask 状态互相影响。具体机制**未追到指令级**，但工程结论明确：这条路线在 S≥8192 不可用。

## 解决配方（两次尝试与回退）

尝试 1：Compare/Select：

```cpp
/* Mask the last kTail columns of one row: colIdx = {S-64 .. S-1}, limit from nvalid[rb].
 * Uses zero-offset Gather for the per-row limit broadcast and a vector compare/select;
 * no scalar readout in the hot loop. */
__aicore__ inline void ApplyTailMask(const LocalTensor<float> &tile, int32_t off,
                                     const LocalTensor<float> &colIdx,
                                     const LocalTensor<float> &negVec,
                                     const LocalTensor<float> &limVec,
                                     const LocalTensor<uint8_t> &maskU8,
                                     const LocalTensor<float> &nvF,
                                     const LocalTensor<uint32_t> &tabZ, int64_t rb)
{
    Gather(limVec, nvF, tabZ, static_cast<uint32_t>(rb * sizeof(float)),
           static_cast<uint32_t>(kTail));
    Compare(maskU8, colIdx, limVec, CMPMODE::GE, static_cast<uint32_t>(kTail));
    Select(tile[off], maskU8, negVec, tile[off], SELMODE::VSEL_TENSOR_TENSOR_MODE,
           static_cast<uint32_t>(kTail));
}
```

尝试 2：elementwise clamp（去掉 Compare/Select）：

```cpp
/* Mask the last kTail columns of one row: colIdx = {S-64 .. S-1}, limit from nvalid[rb].
 * Uses zero-offset Gather for the per-row limit broadcast, then pure elementwise ops:
 *   valid = clamp(limit - col, 0, 1);  tile += (valid - 1) * 1e30
 * (invalid lanes become a large finite negative so Exp underflows to exactly 0).
 * No scalar readout and no Compare/Select in the hot loop; level-2 scalar ops with a
 * 64-lane count are the proven path on dav-m200. */
__aicore__ inline void ApplyTailMask(const LocalTensor<float> &tile, int32_t off,
                                     const LocalTensor<float> &colIdx,
                                     const LocalTensor<float> &oneVec,
                                     const LocalTensor<float> &limVec,
                                     const LocalTensor<float> &tmp,
                                     const LocalTensor<float> &nvF,
                                     const LocalTensor<uint32_t> &tabZ, int64_t rb)
{
    Gather(limVec, nvF, tabZ, static_cast<uint32_t>(rb * sizeof(float)),
           static_cast<uint32_t>(kTail));
    Sub(tmp, limVec, colIdx, static_cast<uint32_t>(kTail));      // limit - col
    Maxs(tmp, tmp, 0.0f, static_cast<uint32_t>(kTail));
    Mins(tmp, tmp, 1.0f, static_cast<uint32_t>(kTail));          // valid = 0/1
    Sub(tmp, oneVec, tmp, static_cast<uint32_t>(kTail));         // 1 - valid
    Muls(tmp, tmp, kMaskNeg, static_cast<uint32_t>(kTail));      // 0 or -1e30
    Add(tile[off], tile[off], tmp, static_cast<uint32_t>(kTail));
}
```

两种都失败后回退到 proven 的 `limit+Duplicate`：

```cpp
            // mask: invalid columns are the tail of the last selected block (prefix limit);
            // ``limit`` is read once per query block (not a reduction result).
            for (int32_t t = 0; t < R; ++t) {
                const int64_t rb = (ts + t) / blkq;
                if (rb != curBlock) {
                    curBlock = rb;
                    int32_t lv = gNv.GetValue(rb);
                    if (lv < 0) { lv = 0; }
                    if (lv > nLanes) { lv = nLanes; }
                    limit = lv;
                }
                if (limit < nLanes) {
                    Duplicate(sBuf[t * nLanes + limit], kMaskNeg,
                              nLanes - static_cast<int32_t>(limit));
                }
                if (nLanes > S) {
                    Duplicate(sBuf[t * nLanes + S], kMaskNeg, nLanes - static_cast<int32_t>(S));
                }
            }
```

回退后直测：tiled S=64/640/6976/11008/12288 `maxabs ≤6.6e-7`、invalid-lane 恰为 0；streaming S=24704/13056 `maxabs ≤7.7e-7`；R1 全量精度 50/50、确定性 5/5。

## 设计决策

- `limit` 每 query block 只读一次（`gNv.GetValue(rb)`），属于低频参数读取，不是归约结果读回；保留它是可接受的。
- 尾段用 `Duplicate` 直接写 `kMaskNeg`（有限 -1e30，不能用 -inf：`Exp(-inf)` 在 310P 上是 NaN），让 `Exp` 下溢到恰好 0。
- 放弃自研 64-lane 向量 mask：收益（去掉每 block 一次 `GetValue`）远小于大 S 精度风险，且失败签名与 S 相关、难定位。

## 系统信息

- 工具链：CANN 9.0.0，`SOC_VERSION=Ascend310P3`。
- 平台：Ascend310P3（dav-m200），8 AIV。
- 相关文件：`op_kernel/sla_softmax.cpp`（`ApplyTailMask`）、`perf/101_SlaFwd/tools/debug_softmax.py`。
- 复现：`debug_softmax.py --case focus`（S=8256/12288）、`--case all`。

## 预防

- 大 S softmax 的尾段优先用 `Duplicate` + `limit`；只有在小 S 且有大收益证据时才考虑向量 mask。
- 向量 mask 的等价性测试必须覆盖 S=8192/8256/11008/12288 等边界，而不只是小 S。
- 看到「行和=1 但部分 lane 值错」时，先检查 mask 的 64-lane 窗口，而不是归约/除法。

## 验证信号

- 尝试 1/2 失败：S=12288 `maxabs=9.052e-01`、`invalid-lane max=3.125e-02`；S=11008 `maxabs=1.000e+00`、`invalid-lane max=1.000e+00`（来源平台：310p；证据等级：tool_observed）。
- 放大诊断：first bad row=1、limit=12288（=S，无需 mask），行尾仍出现 0/0.03125 交替（来源平台：310p；证据等级：tool_observed）。
- 回退 `limit+Duplicate` 后：tiled S=64/640/6976/12288/11008 `maxabs ≤6.557e-07`、invalid-lane=0；streaming S=24704/13056 `maxabs ≤7.749e-07`（来源平台：310p；证据等级：tool_observed）。
- R1 全量精度 50/50、确定性 5/5（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只验证了 dav-m200 + CANN 9.0.0；其它 SoC 的自研向量 mask 行为未验证（不推断可迁移）。
- 本卡只说明「自研 64-lane 向量 mask 在大 S 不可用」，不说明 `Compare`/`Select` 本身在所有场景都不可用（小 S 未失败，但无收益）。
- 未决项（优先）：复现并追根因到指令级（`Compare` 的 mask 写入 / `Select` 的 cmp-mask 读取 / `CreateVecIndex` 首块 `SetValue`+S_V 之间的交互），确认是否存在可安全使用向量 mask 的形状窗口。

## 坏实践

- 用「行和=1」作为 mask 正确的证据：本例行和恰好 1，但部分 lane 被错误置零/未置零。
- 只测小 S 就接入向量 mask。
- 用 -inf 做 mask 哨兵：`Exp(-inf)` 在 310P 上是 NaN，必须用有限 -1e30。

## 误诊

- 曾认为失败是因为 `Compar`/`Select` 的 mask 广播或 `CreateVecIndex` 的 colIdx 在 large firstValue 下构造错误；换成纯 elementwise clamp 后仍复现，说明问题不只在 Compare/Select。
- 曾认为 `limit=S` 的行不可能受 mask 影响；实测该行也被污染，说明向量 mask 的副作用超出了 mask 窗口的预期。
