---
type: Runbook
title: "dav-m200 WholeReduceMax stride 按对计"
description: "m200 的 WholeReduceMax 对 ORDER_VALUE_INDEX 输出 (value,index,pad,pad) 且 dstRepStride 以“对”为单位，WholeReduceSum 的 stride 以元素为单位；m200 无紧凑值模式 ORDER_VALUE，可用配方是 ORDER_VALUE_INDEX 对 + GatherMask 模式 1 去交织。"
tags: [task.debugging, topic.compute.elementwise.type_conversion, topic.compilation, topic.compute.reduction, topic.data_movement.layout_transform]
status: stable
sources: []
created_at: "2026-09-15T16:00:00Z"
updated_at: "2026-12-07T15:49:00Z"
platforms: ["310p"]
aliases: ["PB-183", "WholeReduceMax", "dstRepStride", "WholeReduceSum"]
---

# dav-m200 WholeReduceMax stride 按对计

`applies_to: soc=Ascend310P3 (dav-m200, arch 200x); cann=9.0.0; bisheng=n/a; op_class=all (any reduce-then-broadcast chain: softmax / attention / gating that reduces an axis and re-broadcasts row stats)`
`verified_on: soc=Ascend310P3; cann=9.0.0 (27_MultiMaskAttentionAggregation kw-1 layout probe iter 4, 2026-09-04)`
`unverified_on: soc=Ascend950PR (351x) — different API generation there (ReduceOrder exists; see OL-195); soc=Ascend910 (220x)`

- **Severity**: HIGH — silent garbage broadcast seed; no trap, compiles clean.
- **Status**: CONFIRMED 2026-09-04 (single-fold layout micro-test + full-shape exactness verification).
- **Symptom**: m200 `vcmax` in ORDER_VALUE_INDEX mode writes (value, index, pad, pad) per repeat, and the `dstRepStride` field of the Level-2 `WholeReduceMax(dst, src, mask, repeatTime, dstRepStride, srcBlkStride, srcRepStride)` is expressed in PAIRS: `dstRepStride=1` packs pairs (values land at `dst[2v]`); `dstRepStride=2` spaces them at `dst[4v]`, leaving idx/pad slots at the odd multiples that a value-slot Gather (byte offset `8*v`) then reads as the row max → `exp(x − garbage)` → inf/NaN or silently wrong softmax.
- **Mechanism**: the dst-layout convention differs BETWEEN the two WholeReduce APIs on the same SoC: `WholeReduceSum`'s `dstRepStride` unit is an ELEMENT (`dstRepStride=2` puts values at `dst[2v]` — 7_Sum-proven, re-verified here), and for repeat>1 its results are packed COMPACTLY at element granularity (4 B/item for f32), not one 32 B block per repeat. Neither layout is documented in the installed headers' doc comments. Copying the Sum idiom onto the Max call (the exact observed failure: kw-1 spawn #1 iters 1-3, fp32 row-maxes garbage) therefore lands values at the wrong stride. The converse case on the Sum side — a downstream index table generated with a 32 B step instead of the compact 4 B item step, corrupting the whole result — is the [`wholereducesum_multi_repeat_compact_4b_output`](../precision/wholereducesum_multi_repeat_compact_4b_output.md) case. There is no order-selection escape hatch on this surface: `ReduceOrder::ORDER_VALUE` is ABSENT on m200 (compile error), so the pair layout MUST be handled, not avoided — contrast the 351x fix axis in OL-195.
- **Fix**: keep `dstRepStride=1` (PAIR unit) so values sit at `dst[2v]`, and derive the broadcast Gather's byte-offset table from the empirically pinned slot layout (`8*v` bytes for value slot v). Anchor: `代码片段 27_MultiMaskAttentionAggregation/mmagg_kernel.h.snippet.h（见文末）`. Probe the slot layout once per new (op, dtype) — it is not documented in the installed headers' doc comments.
- **Evidence**: 27_MultiMaskAttentionAggregation 310p (2026-09-04): layout probe iter 4 pinned (value,idx,pad,pad) per repeat; with `dstRepStride=1` row-maxes verified exact vs CPU rowmax on every probed shape N=64..512; rowsum side z-exact (7_Sum ReduceChainA reused verbatim — `reduce_sum_kernel.h`（a5_ops 路径，未迁移）). Full op: Pass A 50/50 T1, Pass B 93/93 T1, det 50/50 bit-exact.
- **Other instances (predicted)**: any m200 kernel that reduces row stats with Max then broadcasts (online-softmax, per-row gating, per-row amax for quant) — especially ports that copy a Sum-proven stride idiom onto the Max call.
- **Cross-ref**: [`OL-195`](ol_195_v220_v351_vec_compute_chain_port_pipebarrier_pipe.md) (351x sibling of the same packing family — fix axis there is `ReduceOrder::ORDER_ONLY_VALUE`, unavailable here), OL-347 (dav-m200 `WholeReduceSum` mask=count semantics), P-P129 (byte-offset Gather broadcast), [`PB-21`](pb_21_pipebarrier_pipe_all_between_tbuf_resident_mte2_lo.md) (same op's arch-220x-era 507015 — different failure). backend=ascendc.

## 适用场景

- 工程形态：Ascend C kernel（attention/softmax 等 UB 向量编程），dav_m200 AI Core。
- API 路径：`WholeReduceMax` / `WholeReduceSum` / `GatherMask`（内置固定模式 1）/ `Brcb` / `Max` / `BinaryRepeatParams`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200 / DAV_2002）+ CANN 9.0.0（与 frontmatter `platforms: [310p]` 一致）。
- 适用粒度：`platform_wide`（结论是 dav_m200 上该 API 组合的行为，不绑定某个 attention 算子）。
- 路线优先级：`recommended_fastpath` —— `ORDER_VALUE_INDEX` 对 + `GatherMask` 模式 1 去交织，是无标量循环的可用快路径；`banned` —— 按 API 文档假定 `ORDER_ONLY_VALUE` 紧凑输出，或把 `WholeReduceSum` 的 stride 惯用法直接复制到 `WholeReduceMax`；`safety_fallback` —— 目标平台不支持 `GatherMask`（如 310P Vector Core）时退化为标量 `CompactPair`（本卡未验证该回退）。
- 明确不适用/未验证：其他 SoC（910B、950 等）的 `WholeReduceMax` 输出布局未验证；310P Vector Core 不支持 `GatherMask` 内置模式 1；本卡只覆盖 fp32 行归约、每 repeat 64 lane、rows≤64 的场景；fp16 行归约与 rows>64 未验证。

## 补充现象：`ORDER_ONLY_VALUE` 仍写双槽，`ORDER_VALUE_INDEX` 对才是可用配方

既有条目已记载：`ReduceOrder::ORDER_VALUE` 在 m200 上不存在（编译错误），因此 pair 布局必须处理。本 trace 进一步补充另一个枚举的行为，两者并不矛盾：

- `ReduceOrder::ORDER_ONLY_VALUE` 在 dav_m200 上**存在**，但对 MAX/MIN **每个 repeat 仍然写两个输出槽**（value 与 index），并不是紧凑的值输出。
- 按 reduce 接口文档，`ORDER_ONLY_VALUE` 的 `dstRepStride` 单位是 4 字节（float）。`dstRepStride=1` 会让第 r+1 个 repeat 从第 r 个 repeat 的第二个槽开始写，相邻 repeat 重叠 4 字节；探针输出呈 `[垃圾, 值, 垃圾, 值, ...]`，值实际落在 `2r+1` 槽（如 1.845、2.026…），偶数槽是被当 float 解释的索引位 denormal（如 3.2e-44）。
- 后果：所谓“紧凑”的 max 向量整体错位，错误 max 进入 `exp(s-m)` 后在舍入边界翻 1 ulp，经 PV 与 out projection 放大，近零输出的 MERE 超门限。
- 因此 m200 上没有“只取值、紧凑输出”的 `WholeReduceMax` 模式可用；**可用的无标量快路径**是 `ORDER_VALUE_INDEX`：它的 `dstRepStride` 单位是 8 字节（float 的 value+index 对），`dstRepStride=1` 正好让每个 repeat 占两个 float、互不重叠，value 固定在 `2r`；随后 `GatherMask` 用内置模式 1（每个 repeat 取偶数索引）把 `[v0,i0,v1,i1,...]` 压成 `[v0,v1,...]`。
- 310P AI Core 上 `GatherMask` 支持内置模式 1–6，且 Counter 模式采用“配置方式二”（`mask` 是总元素数，`repeatTimes` 不生效）。

## 解决配方

### before（错误写法：把 `ORDER_ONLY_VALUE` 当紧凑模式）

```cpp
__aicore__ inline void WholeReduceMaxRows(const LocalTensor<float> &dst, const LocalTensor<float> &src,
                                          int32_t rows)
{
    WholeReduceMax(dst, src, static_cast<int32_t>(64), rows, 1, 1, 8,
                   ReduceOrder::ORDER_ONLY_VALUE);
}
```

```cpp
        const int32_t nRow = static_cast<int32_t>(blk2_);
        for (int32_t c = 0; c < nChunks_; ++c) {
            LocalTensor<float> sc = sUb_[c * MAX_BLK2 * 64];
            if (c == 0) {
                WholeReduceMaxRows(mVec_, sc, nRow);
            } else {
                WholeReduceMaxRows(mVec2_, sc, nRow);
                Max(mVec_, mVec_, mVec2_, nRow);
            }
            PipeBarrier<PIPE_V>();
        }
```

### after（可用写法：`ORDER_VALUE_INDEX` 对 + `GatherMask` 内置模式 1 去交织）

```cpp
// WholeReduceMax on dav-m200 always writes {value, index} pairs for MAX/MIN (the
// ORDER_ONLY_VALUE variant still emits two slots, overlapping at dstRepStride=1).
// Value sits at slot 2r; GatherMask built-in pattern 1 (even lanes) compacts the
// pair array into the per-row max vector without any scalar element loop.
__aicore__ inline void WholeReduceMaxRows(const LocalTensor<float> &dstPairs,
                                          const LocalTensor<float> &src, int32_t rows)
{
    WholeReduceMax(dstPairs, src, static_cast<int32_t>(64), rows, 1, 1, 8,
                   ReduceOrder::ORDER_VALUE_INDEX);
}

__aicore__ inline void CompactPairMax(const LocalTensor<float> &dst, const LocalTensor<float> &pairs,
                                      int32_t rows)
{
    uint64_t rsvd = 0;
    GatherMaskParams gmp(1, 1, 8, 0);
    GatherMask(dst, pairs, static_cast<uint8_t>(1), true,
               static_cast<uint32_t>(2 * rows), gmp, rsvd);
}
```

```cpp
        const int32_t nRow = static_cast<int32_t>(blk2_);
        for (int32_t c = 0; c < nChunks_; ++c) {
            LocalTensor<float> sc = sUb_[c * MAX_BLK2 * 64];
            if (c == 0) {
                WholeReduceMaxRows(mPair_, sc, nRow);
                PipeBarrier<PIPE_V>();
                CompactPairMax(mVec_, mPair_, nRow);
            } else {
                WholeReduceMaxRows(mPair2_, sc, nRow);
                PipeBarrier<PIPE_V>();
                CompactPairMax(mVec2_, mPair2_, nRow);
                PipeBarrier<PIPE_V>();
                Max(mVec_, mVec_, mVec2_, nRow);
            }
            PipeBarrier<PIPE_V>();
        }
```

关键点：`ORDER_VALUE_INDEX` 的 `dstRepStride` 单位是 8 字节（float 的 value+index 对），所以 `dstRepStride=1` 正好让每个 repeat 占两个 float、互不重叠，value 固定在 `2r`；随后 `GatherMask` 用内置模式 1（每个 repeat 取偶数索引）把 `[v0,i0,v1,i1,...]` 压成 `[v0,v1,...]`。

### 验证探针（完整可执行）

```python
# /tmp/probe50.py —— 行 max/求和归约的 API 对照探针
import sys, torch
sys.path.insert(0, "/home/<user>/ported_ops/310P/L4/50_HaloAttention")
import torch_npu, halo_kernel
dev="npu:0"
torch.manual_seed(0)
rows=16
x=torch.randn(rows,64,dtype=torch.float32,device=dev)
for mode,name in [(5,"sum"),(6,"max")]:
    y=torch.ops.npu.halo_math_probe(x.reshape(-1), mode)
    w=y[:rows]; r=y[rows:2*rows]
    ref = x.sum(-1) if name=="sum" else x.max(-1).values
    eq=(w==r)
    print(name, "whole==perrow:", int(eq.sum()), "/", rows)
    print(" vs torch: whole maxabs %.3e perrow maxabs %.3e" % ((w-ref).abs().max().item(), (r-ref).abs().max().item()))
```

```python
# /tmp/probe50c.py —— ORDER_VALUE_INDEX 对 + GatherMask 模式 1 去交织探针
import sys, torch
sys.path.insert(0, "/home/<user>/ported_ops/310P/L4/50_HaloAttention")
import torch_npu, halo_kernel
dev="npu:0"
for rows in (16, 9, 49, 64):
    torch.manual_seed(rows)
    x=torch.randn(rows,64,dtype=torch.float32,device=dev)
    y=torch.ops.npu.halo_math_probe(x.reshape(-1), 8)
    pairs=y[:2*rows]; got=y[1024:1024+rows]
    ref=x.max(-1).values
    print(f"rows={rows} gather match {int((got==ref).sum())}/{rows}  pairs_v@2r match {int((pairs[0::2]==ref).sum())}")
```

探针输出（修复路径）：`rows=16 gather match 16/16`、`rows=9 gather match 9/9`、`rows=49 gather match 49/49`、`rows=64 gather match 64/64`。

## 设计决策

- **为什么不用逐行 `ReduceMax`**：逐行 count 模式会在热循环里引入 `V_S` 同步与标量 `GetValue`，正是本次优化要消除的成本（详见 [HaloAttention softmax 向量化](../performance/ascendc_highlevel_softmax_api_replaces_row_reduction.md)）。
- **为什么不用 `BlockReduceMax` 两趟**：实测其 mask 语义与预期不符（首趟 128 个块最大值只对上 32 个），且第二趟输出 stride 不是紧凑的，放弃。
- **为什么不用 `ORDER_ONLY_VALUE + dstRepStride=2`**：即便不重叠，仍会留下未使用的 index 槽，无法直接喂给 `Brcb`；不如直接取对再硬件去交织。
- **为什么 `ORDER_VALUE_INDEX` 的 stride 单位是 8 字节**：每个元素是 `(value, index)` 两个 float 的 pair；`dstRepStride=1` 前进 8 字节，正好跨过一个 pair。
- **路线档位**：`recommended_fastpath`；如果目标平台不支持 `GatherMask`（如 310P Vector Core），退化为标量 `CompactPair`（本卡未验证该回退）。

## 系统信息

- 平台：Ascend310P3（dav-2002），CANN 9.0.0，AI Core。
- 相关文件：`310P/L4/50_HaloAttention/op_kernel/halo_attention.cpp`（行归约 helper 与 softmax 块）、`310P/L4/50_HaloAttention/op_host/halo_attention.cpp`（`halo_math_probe` 入口）。
- 头文件依据：`basic_api/kernel_operator_vec_reduce_intf.h`、`basic_api/kernel_operator_vec_gather_mask_intf.h`、`basic_api/kernel_struct_gather.h`、`basic_api/kernel_struct_brcb.h`。

## 验证信号

本 trace 增补（2026-12-04，310P HaloAttention softmax 向量化）；既有 2026-09-04 布局微测与全量信号见上文 Evidence 条目。

- 行归约探针：`WholeReduceMax(ORDER_ONLY_VALUE)` 与逐行 `ReduceMax` 相等 0/16；`WholeReduceSum` 与逐行 `ReduceSum(count=64)` 相等 16/16、maxabs 0（来源平台：310p；证据等级：tool_observed）。
- 修复路径探针：`ORDER_VALUE_INDEX` 对的 value 固定在 `2r` 槽、与 torch max 全部相等；`GatherMask` 内置模式 1 去交织在 rows=9/16/49/64 上全部相等（来源平台：310p；证据等级：tool_observed）。
- 向量化首跑精度回退：fp16 `case 0` matched=0.8699、maxabs=1.953e-03、MERE=2.256e-03；同一代码改动前全量 50/50（来源平台：310p；证据等级：tool_observed）。
- 修复后精度：fp16 matched=0.9938、MERE=2.365e-4；fp32 matched=0.9941、MERE=6.84e-6；bf16 matched=0.9971、MERE=4.184e-4（3/3 PASS）；最终全量 50/50（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 Ascend310P3/dav_m200 的 AI Core 上验证；其他 SoC 的 `WholeReduceMax` 输出布局未验证，不能直接套用（910B、950 等未验证）。
- `GatherMask` 内置模式 1 在 310P Vector Core 不支持；该场景只能走未验证的标量 `CompactPair` 回退。
- 本卡只覆盖 fp32 行归约、每 repeat 64 lane、rows≤64 的场景；fp16 行归约与 rows>64 未验证。
- **未决项（优先）**：`ORDER_ONLY_VALUE` 在 dav_m200 上为何仍写双槽（value/index 槽位顺序、是否属于已知 errata）未追到指令级；下一步应对照官方 ISA/errata 或在最小 probe 上扫描 `ORDER_ONLY_VALUE/ORDER_INDEX_VALUE/ORDER_ONLY_INDEX` 的原始输出，把机制追到硬件语义层。

## 坏实践

- 按 API 文档字面假定 `ORDER_ONLY_VALUE` 一定紧凑输出，不先用最小 probe 验证布局。
- 在同一归约调用里混用不同语义的 `dstRepStride` 单位（`ORDER_VALUE_INDEX` 为 8 字节、`ORDER_ONLY_VALUE` 为 4 字节）；写错单位不会编译报错，只会静默错位。
- 把 `WholeReduceSum` 的 stride 惯用法直接复制到 `WholeReduceMax`（Sum 的单位是元素，Max 的 pair 模式单位是对）。
- 把“softmax 与 vendor 有 1 ulp 差异”直接归因于求和顺序，而不先检查 max 是否本身错误。

## 误诊

一开始怀疑 `WholeReduceSum` 的归约顺序与 vendor bmm/softmax 不同。为此对比了 `ReduceSum(count=64)` 与 `WholeReduceSum` 的实现，并写了行归约探针；探针证明两者逐位相同（16/16，maxabs 0），求和顺序不是原因。真正的错误在 `WholeReduceMax` 的槽位布局。这个误诊方向的排除过程也说明：先用一个覆盖多个 API 的最小 probe 对照，比逐层反汇编更快。

## 内嵌代码片段

### 27_MultiMaskAttentionAggregation/mmagg_kernel.h.snippet.h

```cpp
        SyncM3V_(pipe_);
        absC_[e] += k;
        pendC_[e] -= k;
        if (pendC_[e] > 0) {
            for (int64_t i = 0; i < pendC_[e]; ++i) {
                stage.SetValue(static_cast<int32_t>(i),
                               stage.GetValue(static_cast<int32_t>(k + i)));
            }
            SyncSV_(pipe_);
        }
    }

    // ================= legacy path (P % Q != 0) — verified, untouched =====
    __aicore__ inline void ProcessRun_(int64_t c, int64_t pa, int64_t pb)
    {
        curClass_ = c;
        SyncVM3_(pipe_);
        DataCopy(outGm_[stageAbs_], stage, static_cast<int32_t>(k));
        SyncM3V_(pipe_);
        stageAbs_ += k;
        pending_ -= k;
        if (pending_ > 0) {
            for (int64_t i = 0; i < pending_; ++i) {
                stage.SetValue(static_cast<int32_t>(i),
                               stage.GetValue(static_cast<int32_t>(k + i)));
            }
            SyncSV_(pipe_);
        }
    }
```
