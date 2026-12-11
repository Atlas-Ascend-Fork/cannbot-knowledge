---
type: "Runbook"
title: "AscendC 高阶 SoftMax API 替代逐行归约"
description: "用 SoftMax<float> 高阶 API + host GetSoftMaxMaxTmpSize/SoftMaxTilingFunc 替换逐行 ReduceMax/Gather/ReduceSum 链。"
tags: [task.optimization, topic.compute.normalization, topic.implementation.api_layer.high_level_api]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-07T02:22:24Z'
platforms: [310p]
---
# AscendC 高阶 SoftMax API 替代逐行归约
## 现象

SlaFwd 在 Ascend310P3（dav-m200，CANN 9.0.0）上经过 R1 行批处理后，`sla_softmax` 的 tiled 路径（S≤12288）仍是逐行小算子链：

```cpp
for (int32_t t = 0; t < R; ++t) {
    ReduceMax(mVals[t * 8], sBuf[t * DP], scratch, DP);
}
for (int32_t t = 0; t < R; ++t) {
    Gather(work[t * DP], mVals, tabZ, t * 8 * 4, DP);
}
Sub(sBuf, sBuf, work, R * nLanes);
Exp(sBuf, sBuf, R * nLanes);
for (int32_t t = 0; t < R; ++t) {
    ReduceSum(dVals[t * 8], sBuf[t * DP], scratch, DP);
}
for (int32_t t = 0; t < R; ++t) {
    Gather(work[t * DP], dVals, tabZ, t * 8 * 4, DP);
}
Div(sBuf, sBuf, work, R * nLanes);
```

R6 的 pipe 画像显示：小例 tiled 路径 `scalar_time` 占 softmax 的 75–81%，vec 32–45%，MTE<1%——瓶颈是逐行小算子的标量发射，不是数据搬运。此前的 R6 只把逐行 Gather 合并成整块 Gather，实测收益 <1% 且 case7 回退；说明必须把整条「归约-广播-exp-归一化」链换掉。

同问题域的另一条 310P 轨迹（HaloAttention，`op_kernel/halo_attention.cpp`，CANN 9.0.0）给出另一种形态：`halo_attn` 占单个代表 case 总 kernel 时间约 74%，softmax 段对每个 row、每个 64 列 chunk 做 `ReduceMax + VSyncScalar + GetValue` 与 `ReduceSum + VSyncScalar + GetValue`，每行每 chunk 至少两次 V_S 同步；把整段改成整块行归约（路线 B，见下）后，同一 15 例样本相对向量化前 geomean 提升约 58%，精度保持 50/50。

## 适用场景

- 工程形态：kernel 直调 + host tiling 计划（Ascend C 高阶 API）。
- API 路径：`#include "activation/softmax.h"`、`AscendC::SoftMax<float>(dst, src, sharedTmpBuffer, tiling, shapeInfo)`、host `AscendC::GetSoftMaxMaxTmpSize(ge::Shape{R,S}, 4, false)` + `AscendC::SoftMaxTilingFunc(shape, 4, maxTmp, t)`、`AscendC::tiling::SoftMaxTiling`/`SoftMaxShapeInfo`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0（移植自 L4#18 SelfAttention 的已验证结构）。
- 适用粒度：operator_family（行式 softmax 的 tiled 路径）。
- 路线优先级：recommended_fastpath。
- 不适用/未验证：streaming 路径（S>kChunk）在本轮未改，仍用 proven 3-pass；S 极大且需多 chunk 的场景未验证。
- 路线 B 补充（同平台另一条轨迹）：工程形态为 UB 向量编程的手工整块行归约；API 路径为 `WholeReduceMax(ORDER_VALUE_INDEX)`、`WholeReduceSum`、`GatherMask`（内置模式 1）、`Brcb`、`Sub`/`Mul`（`BinaryRepeatParams` 行广播）、`Exp`（分块）、`Duplicate`、`Cast`；适用粒度 `operator_family`（block-window attention 的逐行 softmax）。
- 路线 B 的路线优先级：`recommended_fastpath`（前提是 `WholeReduceMax` 的 pair 布局已按 [pb_183](../compilation/pb_183_dav_m200_wholereducemax_dstrepstride_unit_is_a_p.md) 处理，且使用本节末尾逐字补录的三个 helper）；`banned`：未处理 pair 布局的 WholeReduce 批量归约（既有 H1/H1fix）。
- 路线 B 不适用/未验证：依赖 GatherMask 的 310P AI Core 支持；行宽不是 64 的整数倍且无法列掩码补齐的场景未验证；其他 SoC 未验证。

## 根因

逐行归约链的每一次 `ReduceMax/ReduceSum/Gather` 都是一次小向量发射，标量单元要计算地址、下发指令、维护 mask；对 R 行重复 R 次后，标量发射时间（75–81%）远大于实际向量计算（32–45%）。高阶 SoftMax API 把这些步骤编译成内部批量实现，kernel 只发一次调用；tiling 由 host 按 (R,S) 生成，kernel 只需把 256B tiling 块拷进 UB 并 unpack 成结构体。

路线 B 视角下，瓶颈同样是标量同步：`ReduceMax/ReduceSum` 的 count 模式在每次调用内部产生 `V_S` 事件并读回标量（`GetValue`），逐行调用把同步次数放大到 `rows × nChunks × 2`；每行只处理 64 个 fp32（一个 repeat），向量单元利用率低，标量读回又打断向量流水。整块归约把同步从每行两次降到每 task 常数次，因此能拿到同量级的收益；但前提是 `WholeReduceMax` 的 pair 布局必须正确处理，否则 max 向量本身错误（见 [pb_183](../compilation/pb_183_dav_m200_wholereducemax_dstrepstride_unit_is_a_p.md)）。

## 解决配方

kernel 的 tiled 分支改为 `SoftMax<float>`；host 生成并缓存 `SoftMaxTiling` 计划。

### 路线 B：手工整块行归约（`WholeReduceMax` 对 + `GatherMask` + `Brcb`）

适用条件：需要保留自研 mask/分块布局、或高阶 SoftMax API 的 workspace/tiling 约束不适用时；平台必须是支持 `GatherMask` 内置模式的 310P AI Core。若 `WholeReduceMax` 的 pair 布局未处理（`ORDER_ONLY_VALUE` 双槽重叠或 stride 单位写错），该路线会精度红——先按 [pb_183](../compilation/pb_183_dav_m200_wholereducemax_dstrepstride_unit_is_a_p.md) 的结论用 `ORDER_VALUE_INDEX` 对 + `GatherMask` 模式 1 去交织。

#### before（逐行 + 标量同步）

```cpp
        // ---- softmax over all chunks (max / exp+sum / normalise) ----------
        for (int32_t i = 0; i < blk2_; ++i) {
            float mx = kMaskVal;
            for (int32_t c = 0; c < nChunks_; ++c) {
                LocalTensor<float> row = sUb_[c * MAX_BLK2 * 64 + i * 64];
                ReduceMax(redUb_, row, redUb_[64], 64, false);
                VSyncScalar();
                const float v = redUb_.GetValue(0);
                if (v > mx) {
                    mx = v;
                }
            }
            // Vendor fp16-softmax recipe (probe-verified 2026-11-28, dav-m200):
            //   the max subtraction happens in **fp16** (the difference is rounded to
            //   fp16), then exp / sum / divide run in fp32 and the result is rounded
            //   once at the end.  Subtracting in fp32 puts ~50% of outputs 1 ulp away
            //   from torch.softmax (measured: bit-exact 1.0000 for n=36..4096 after
            //   this change vs 0.48..0.57 before).
            // fp16 golden (device F.softmax on an fp16 tensor): max subtraction in fp16.
            // bf16 golden (CPU dtype-faithful literal): every op runs in fp32 with a single
            // bf16 rounding, so the subtraction must stay fp32 there.
            const bool fp16Soft = (roundMode_ == 1);   // fp16 device golden only (0=fp32, 2=bf16)
            const half hNegMx = static_cast<half>(-mx);
            const float fNegMx = -mx;
            float sum = 0.0f;
            for (int32_t c = 0; c < nChunks_; ++c) {
                LocalTensor<float> row = sUb_[c * MAX_BLK2 * 64 + i * 64];
                if (fp16Soft) {
                    Cast(rdH_, row, RoundMode::CAST_NONE, 64);
                    Adds(rdH_, rdH_, hNegMx, 64);
                    Cast(row, rdH_, RoundMode::CAST_NONE, 64);
                    Maxs(row, row, -1.0e30f, 64);   // fp16 -inf (masked lanes) -> finite, exp -> 0
                } else {
                    Adds(row, row, fNegMx, 64);
                }
                Exp(row, row, 64);
                VSyncScalar();
                ReduceSum(redUb_, row, redUb_[64], 64);
                VSyncScalar();
                sum += redUb_.GetValue(0);
            }
            const float inv = 1.0f / sum;
            for (int32_t c = 0; c < nChunks_; ++c) {
                LocalTensor<float> row = sUb_[c * MAX_BLK2 * 64 + i * 64];
                Muls(row, row, inv, 64);
            }
        }
        PipeBarrier<PIPE_ALL>();
```

#### after（整块行归约 + 行广播）

```cpp
        // ---- softmax over all chunks, fully vectorised --------------------
        // Per-row max: WholeReduceMax per chunk (64 lanes) then a vector Max of
        // the per-chunk row maxima.  No scalar GetValue in the task loop.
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

        // Vendor fp16-softmax recipe (probe-verified 2026-11-28, dav-m200):
        //   the max subtraction happens in **fp16** (the difference is rounded to
        //   fp16), then exp / sum / divide run in fp32 and the result is rounded
        //   once at the end.  Subtracting in fp32 puts ~50% of outputs 1 ulp away
        //   from torch.softmax (measured: bit-exact 1.0000 for n=36..4096 after
        //   this change vs 0.48..0.57 before).
        // fp16 golden (device F.softmax on an fp16 tensor): max subtraction in fp16.
        // bf16 golden (CPU dtype-faithful literal): every op runs in fp32 with a single
        // bf16 rounding, so the subtraction must stay fp32 there.
        // fp32->fp16 sub then round: the exact difference of two fp16 values is
        // representable, so fp32 subtract + RNE-fp16 round == fp16 arithmetic
        // (only far-below-max lanes can double-round, and exp makes them 0).
        const bool fp16Soft = (roundMode_ == 1);   // fp16 device golden only (0=fp32, 2=bf16)
        BrcbRows(mBrcb_, mVec_, nRow);
        PipeBarrier<PIPE_V>();
        for (int32_t c = 0; c < nChunks_; ++c) {
            const int32_t n = static_cast<int32_t>(blk2_ * 64);
            LocalTensor<float> sc = sUb_[c * MAX_BLK2 * 64];
            SubRowsBcast(sc, sc, mBrcb_, nRow);
            if (fp16Soft) {
                RoundFp16Chunked(sc, rdH_, n);   // fp16 arithmetic rounding of the diff
            }
            Maxs(sc, sc, -1.0e30f, n);   // fp16 -inf (masked lanes) -> finite, exp -> 0
            ExpChunk(sc, sc, n);         // Exp errata: <=128 lanes per call
            PipeBarrier<PIPE_V>();
        }

        // Per-row sum across the chunks, then 1/sum and the row broadcast.
        for (int32_t c = 0; c < nChunks_; ++c) {
            LocalTensor<float> sc = sUb_[c * MAX_BLK2 * 64];
            if (c == 0) {
                WholeReduceSumRows(sumVec_, sc, nRow);
            } else {
                WholeReduceSumRows(sumVec2_, sc, nRow);
                Add(sumVec_, sumVec_, sumVec2_, nRow);
            }
            PipeBarrier<PIPE_V>();
        }
        Duplicate(ones_, 1.0f, nRow);
        PipeBarrier<PIPE_V>();
        Div(sumVec_, ones_, sumVec_, nRow);   // inv = 1 / sum (fp32 RN, same as scalar)
        BrcbRows(iBrcb_, sumVec_, nRow);
        PipeBarrier<PIPE_V>();
        for (int32_t c = 0; c < nChunks_; ++c) {
            LocalTensor<float> sc = sUb_[c * MAX_BLK2 * 64];
            MulRowsBcast(sc, iBrcb_, nRow);
            PipeBarrier<PIPE_V>();
        }
        PipeBarrier<PIPE_ALL>();
```

行广播与列掩码 helper（同一 kernel 内，完整函数级）：

```cpp
// One repeat processes 64 floats = 8 blocks; the next row is 8 blocks later.
// vec is the Brcb block-replicated vector: block r holds v_r x8, so
// src1BlkStride=0 replays it across the row and src1RepStride=1 advances one
// block per row.
__aicore__ inline void BrcbRows(const LocalTensor<float> &dstBrcb, const LocalTensor<float> &compact,
                                int32_t rows)
{
    BrcbRepeatParams rp(1, 8);
    rp.src0BlkStride = 1;
    rp.src0RepStride = 1;
    Brcb(dstBrcb, compact, static_cast<uint8_t>((rows + 7) / 8), rp);
}

__aicore__ inline void SubRowsBcast(const LocalTensor<float> &dst, const LocalTensor<float> &src,
                                    const LocalTensor<float> &vec, int32_t rows)
{
    BinaryRepeatParams p(1, 1, 0, 8, 8, 1);
    Sub(dst, src, vec, static_cast<uint64_t>(64), static_cast<uint8_t>(rows), p);
}

__aicore__ inline void MulRowsBcast(const LocalTensor<float> &dst, const LocalTensor<float> &vec,
                                    int32_t rows)
{
    BinaryRepeatParams p(1, 1, 0, 8, 8, 1);
    Mul(dst, dst, vec, static_cast<uint64_t>(64), static_cast<uint8_t>(rows), p);
}

// dst[r, c] = src[r, c] * colMask[c] + colBias[c]  (same vector for all rows)
__aicore__ inline void ApplyColMask(const LocalTensor<float> &dst, const LocalTensor<float> &colMask,
                                    const LocalTensor<float> &colBias, int32_t rows)
{
    BinaryRepeatParams p(1, 1, 1, 8, 8, 0);
    Mul(dst, dst, colMask, static_cast<uint64_t>(64), static_cast<uint8_t>(rows), p);
    Add(dst, dst, colBias, static_cast<uint64_t>(64), static_cast<uint8_t>(rows), p);
}
```

part-chunk 列掩码也从逐行 `Duplicate` 改成一次列向量乘加（`ApplyColMask`，见上），整块 `Exp`/`Div` 覆盖所有行。`WholeReduceMaxRows`/`CompactPairMax` 的 pair 布局实现见 [pb_183](../compilation/pb_183_dav_m200_wholereducemax_dstrepstride_unit_is_a_p.md)；`WholeReduceSumRows`/`RoundFp16Chunked`/`ExpChunk` 为同文件既有 helper，其完整定义见本节末尾补录。

#### 两条路线的选用条件

- 选路线 A（高阶 SoftMax API）：标准「最后一维 softmax」形态、能接受 host 生成 `SoftMaxTiling` 与 48KB workspace 上限、希望 kernel 代码最简；本 trace 的 SlaFwd tiled 路径已验证 50/50 与相对 R3 的 13 例 geomean +14.36%。
- 选路线 B（手工整块行归约）：已有自研 mask/分块布局需要保留、或高阶 API 的 `srcM/srcK` 语义/workspace 上限不匹配（如 block-window attention 的 per-chunk 列掩码）；前提是 `WholeReduceMax` 用 `ORDER_VALUE_INDEX` 对 + `GatherMask` 模式 1 去交织，且平台支持 GatherMask；本 trace 的 HaloAttention 已验证 50/50 与同算子 15 例相对向量化前 geomean +58%。
- 两条路线都不等于「未处理 pair 布局的 WholeReduce 批量归约」：后者是既有 H1/H1fix 的失败形态，仍然 `banned`。

## 完整代码（完整实现）

### kernel：sla_softmax（RW2 终版，完整函数）

```cpp
/*
 * L4#101 SlaFwd — 310P (dav-m200) fused mask + softmax kernel (Round 1).
 *
 * Replaces the pure-torch chain
 *     sc = masked_fill(sc, ~tok_valid, -inf);  p = torch.softmax(sc, -1)
 * for the sparse branch.  On 310P that chain costs 5 full passes over the fp32 score
 * tensor; this kernel does one read and one write of the same bytes.
 *
 * Mask structure (unchanged from the pre-round implementation): the selected block list
 * ``lut`` is sorted ascending, so ``tok = lut*BLKK + i`` is valid for a prefix of the
 * S = real_topk*BLKK columns.  One int32 per (bh, query block) — ``limit`` — fully
 * describes it: limit = sum_j clamp(L - lut_j*BLKK, 0, BLKK).  ``limit`` is read once per
 * query block (low-frequency parameter read, not a reduction result).
 *
 * Round-1 changes (performance-form rework):
 *   - tiled path: rows are reduced in batches; per-row max/sum results are broadcast with
 *     zero-offset Gather + tile-wide Sub/Exp/Div instead of per-row scalar GetValue +
 *     Duplicate.  No hot-loop scalar readout of reduction results.
 *   - streaming path: unchanged proven 3-pass implementation (per-row scalar readout
 *     retained; S > kChunk occurs in one benchmark case).
 *
 * Positional math: m = max_{j<limit} s[j]; e = exp(s-m) (masked lanes underflow to exactly
 * 0 through the finite -1e30 sentinel — Exp(-inf) is NaN on 310P); denom = sum e;
 * p = e/denom.  The tiled path normalises with Div (was 1/sum * x; <=1 ulp).
 */
#include "kernel_operator.h"
#include "activation/softmax.h"

using namespace AscendC;

#if defined(__NPU_ARCH__) && (__NPU_ARCH__ != 2002)
#error "sla_softmax (310P migration) must be compiled with SOC_VERSION=Ascend310P3 (__NPU_ARCH__==2002)"
#endif

namespace {

constexpr int32_t kChunk = 12288;      // fp32 elements per tile / streaming chunk (3 bufs = 144KB UB)
constexpr int32_t kMaxTileRows = 128;  // rows per tiled iteration (bounded by kChunk/nLanes too)
constexpr float kMaskNeg = -1.0e30f;   // finite mask sentinel (never -inf: Exp(-inf)=NaN)
constexpr int32_t kSlot = 8;           // one 32B slot per row scalar

__aicore__ inline int64_t Mini64(int64_t a, int64_t b) { return a < b ? a : b; }
__aicore__ inline int32_t Lanes16(int64_t v) { return static_cast<int32_t>((v + 15) / 16 * 16); }

}  // namespace

extern "C" __global__ __aicore__ void sla_softmax(
    GM_ADDR scoresGm, GM_ADDR pGm, GM_ADDR nvalidGm, GM_ADDR tilingGm,
    int64_t rows, int64_t S, int64_t blkq, int64_t outHalf, int64_t tileRows, int64_t wsBytes)
{
    GlobalTensor<float> gScores;
    GlobalTensor<float> gP;
    GlobalTensor<half> gPh;
    GlobalTensor<int32_t> gNv;
    GlobalTensor<uint8_t> gT;
    gScores.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(scoresGm));
    gP.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(pGm));
    gPh.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(pGm));
    gNv.SetGlobalBuffer(reinterpret_cast<__gm__ int32_t *>(nvalidGm), 1 << 20);
    gT.SetGlobalBuffer(reinterpret_cast<__gm__ uint8_t *>(tilingGm));

    if (S <= 0 || rows <= 0 || blkq <= 0) {
        return;
    }

    TPipe pipe;
    TBuf<TPosition::VECCALC> bufF;
    TBuf<TPosition::VECCALC> bufTabZ;
    TBuf<TPosition::VECCALC> bufScal;
    TBuf<TPosition::VECCALC> bufScratch;
    pipe.InitBuffer(bufF, static_cast<uint32_t>(kChunk * 3 * 4));   // tile, vsum, work
    pipe.InitBuffer(bufTabZ, static_cast<uint32_t>(kChunk * 4));    // SoftMax API workspace (<=48KB)
    pipe.InitBuffer(bufScal, static_cast<uint32_t>(2 * kMaxTileRows * kSlot * 4));
    pipe.InitBuffer(bufScratch, 1024);
    LocalTensor<float> f = bufF.Get<float>();
    LocalTensor<float> sBuf = f;                    // kChunk lanes (tile / max accumulator)
    LocalTensor<float> vsum = f[kChunk];            // streaming sum accumulator / denom vector
    LocalTensor<float> work = f[2 * kChunk];        // staging / broadcast tile
    // tiled-path SoftMax API operands reuse the three fp32 regions (streaming path is
    // mutually exclusive with the tiled path); the 48KB zero-table slot becomes the
    // API workspace.
    LocalTensor<float> smSrc = f;
    LocalTensor<float> smDst = f[kChunk];
    LocalTensor<half> smPh = f[2 * kChunk].ReinterpretCast<half>();
    LocalTensor<uint8_t> smWs = bufTabZ.Get<uint8_t>();
    LocalTensor<float> mVals = bufScal.Get<float>();
    LocalTensor<float> dVals = bufScal.Get<float>();
    dVals = dVals[kMaxTileRows * kSlot];
    LocalTensor<float> scratch = bufScratch.Get<float>();

    const int64_t nblk = GetBlockNum();
    const int64_t blk = GetBlockIdx();
    const int64_t r0 = rows * blk / nblk;
    const int64_t r1 = rows * (blk + 1) / nblk;
    if (r0 >= r1) {
        return;
    }

    const int32_t nLanes = Lanes16(S);

    if (S <= kChunk) {
        // ---------------- tiled path: AscendC high-level SoftMax API ----------------
        // Proven structure from L4#18 SelfAttention's sa_softmax (50/50 on this SoC):
        // the per-row reduce/broadcast/exp/div chain runs inside SoftMax<float>, so
        // there are no per-row vector calls or scalar readouts.  #101's prefix mask
        // (nvalid limit + finite -1e30 sentinel) is applied before the API call.
        const int32_t R = static_cast<int32_t>(tileRows);
        LocalTensor<uint8_t> tb = bufScratch.Get<uint8_t>();
        DataCopy(tb, gT, 256);
        PipeBarrier<PIPE_ALL>();
        AscendC::tiling::SoftMaxTiling st;
        LocalTensor<int32_t> ti = bufScratch.Get<int32_t>();
        int32_t *stWords = reinterpret_cast<int32_t *>(&st);
        constexpr int32_t kTilingWords =
            static_cast<int32_t>(sizeof(AscendC::tiling::SoftMaxTiling) / sizeof(int32_t));
        for (int32_t i = 0; i < kTilingWords; ++i) {
            stWords[i] = ti.GetValue(i);
        }
        AscendC::SoftMaxShapeInfo si;
        si.srcM = static_cast<uint32_t>(R);
        si.srcK = static_cast<uint32_t>(S);
        si.oriSrcM = static_cast<uint32_t>(R);
        si.oriSrcK = static_cast<uint32_t>(S);
        int64_t curBlock = -1;
        int64_t limit = 0;
        for (int64_t ts = r0; ts < r1; ts += R) {
            const int32_t rt = static_cast<int32_t>(Mini64(R, r1 - ts));
            DataCopyParams lp;
            lp.blockCount = static_cast<uint16_t>(rt);
            lp.blockLen = static_cast<uint16_t>(S * 4 / 32);
            lp.srcStride = 0;
            lp.dstStride = 0;
            DataCopy(smSrc, gScores[ts * S], lp);
            if (rt < R) {
                Duplicate(smSrc[rt * static_cast<int32_t>(S)], 0.0f,
                          (R - rt) * static_cast<int32_t>(S));
            }
            PipeBarrier<PIPE_ALL>();
            // mask: invalid columns are the tail of the last selected block (prefix limit)
            for (int32_t t = 0; t < rt; ++t) {
                const int64_t rb = (ts + t) / blkq;
                if (rb != curBlock) {
                    curBlock = rb;
                    int32_t lv = gNv.GetValue(rb);
                    if (lv < 0) {
                        lv = 0;
                    }
                    if (lv > S) {
                        lv = static_cast<int32_t>(S);
                    }
                    limit = lv;
                }
                if (limit < static_cast<int32_t>(S)) {
                    Duplicate(smSrc[t * static_cast<int32_t>(S) + limit], kMaskNeg,
                              static_cast<int32_t>(S) - static_cast<int32_t>(limit));
                }
            }
            PipeBarrier<PIPE_V>();
            SoftMax<float>(smDst, smSrc, smWs, st, si);
            PipeBarrier<PIPE_V>();
            if (outHalf != 0) {
                Cast(smPh, smDst, RoundMode::CAST_NONE, R * static_cast<int32_t>(S));
                PipeBarrier<PIPE_ALL>();
                DataCopyParams p;
                p.blockCount = static_cast<uint16_t>(rt);
                p.blockLen = static_cast<uint16_t>(S * 2 / 32);
                p.srcStride = 0;
                p.dstStride = 0;
                DataCopy(gPh[ts * S], smPh, p);
            } else {
                PipeBarrier<PIPE_ALL>();
                DataCopyParams p;
                p.blockCount = static_cast<uint16_t>(rt);
                p.blockLen = static_cast<uint16_t>(S * 4 / 32);
                p.srcStride = 0;
                p.dstStride = 0;
                DataCopy(gP[ts * S], smDst, p);
            }
            PipeBarrier<PIPE_ALL>();
        }
    } else {
        // ---------------- streaming 3-pass path (S > kChunk) ----------------
        int64_t curBlock = -1;
        int64_t limit = 0;
        for (int64_t r = r0; r < r1; ++r) {
            const int64_t rb = r / blkq;
            if (rb != curBlock) {
                curBlock = rb;
                int32_t lv = gNv.GetValue(rb);
                if (lv < 0) {
                    lv = 0;
                }
                if (lv > S) {
                    lv = static_cast<int32_t>(S);
                }
                limit = lv;
            }
            const int64_t base = r * S;
            float rowMax;
            float denom;

            Duplicate(sBuf, kMaskNeg, kChunk);
            for (int64_t j = 0; j < S; j += kChunk) {
                const int32_t cnt = static_cast<int32_t>(Mini64(kChunk, S - j));
                DataCopy(work, gScores[base + j], cnt);
                PipeBarrier<PIPE_ALL>();
                const int64_t vl = limit - j;
                if (vl < cnt) {
                    if (vl <= 0) {
                        Duplicate(work, kMaskNeg, cnt);
                    } else {
                        Duplicate(work[vl], kMaskNeg, static_cast<int32_t>(cnt - vl));
                    }
                }
                Max(sBuf, sBuf, work, cnt);
                PipeBarrier<PIPE_ALL>();
            }
            ReduceMax(mVals, sBuf, work, kChunk);
            PipeBarrier<PIPE_V>();
            rowMax = mVals.GetValue(0);

            Duplicate(vsum, 0.0f, kChunk);
            for (int64_t j = 0; j < S; j += kChunk) {
                const int32_t cnt = static_cast<int32_t>(Mini64(kChunk, S - j));
                DataCopy(work, gScores[base + j], cnt);
                PipeBarrier<PIPE_ALL>();
                const int64_t vl = limit - j;
                if (vl < cnt) {
                    if (vl <= 0) {
                        Duplicate(work, kMaskNeg, cnt);
                    } else {
                        Duplicate(work[vl], kMaskNeg, static_cast<int32_t>(cnt - vl));
                    }
                }
                Adds(work, work, -rowMax, cnt);
                Exp(work, work, cnt);
                Add(vsum, vsum, work, cnt);
                PipeBarrier<PIPE_ALL>();
            }
            ReduceSum(dVals, vsum, work, kChunk);
            PipeBarrier<PIPE_V>();
            denom = dVals.GetValue(0);

            for (int64_t j = 0; j < S; j += kChunk) {
                const int32_t cnt = static_cast<int32_t>(Mini64(kChunk, S - j));
                DataCopy(sBuf, gScores[base + j], cnt);
                PipeBarrier<PIPE_ALL>();
                const int64_t vl = limit - j;
                if (vl < cnt) {
                    if (vl <= 0) {
                        Duplicate(sBuf, kMaskNeg, cnt);
                    } else {
                        Duplicate(sBuf[vl], kMaskNeg, static_cast<int32_t>(cnt - vl));
                    }
                }
                Adds(sBuf, sBuf, -rowMax, cnt);
                Exp(sBuf, sBuf, cnt);
                Duplicate(vsum, denom, cnt);
                Div(sBuf, sBuf, vsum, cnt);
                if (outHalf != 0) {
                    LocalTensor<half> hOut = vsum.ReinterpretCast<half>();
                    Cast(hOut, sBuf, RoundMode::CAST_NONE, cnt);
                }
                PipeBarrier<PIPE_ALL>();
                if (outHalf != 0) {
                    DataCopy(gPh[base + j], vsum.ReinterpretCast<half>(), cnt);
                } else {
                    DataCopy(gP[base + j], sBuf, cnt);
                }
                PipeBarrier<PIPE_ALL>();
            }
        }
    }
}
```

### host：tiling 计划

```cpp
#include "activation/softmax_tiling.h"

/* SoftMax high-level API plan (L4#18 sa_softmax structure): 256B tiling block +
 * per-row-of-tile workspace.  The kernel allocates 48KB for the API workspace, so the
 * plan shrinks the tile rows until it fits; the streaming path (S > kChunk) uses a
 * dummy plan.  Cached per (device, S) with a first-build sync (E34). */
struct SoftMaxPlan {
    at::Tensor tiling;
    int64_t tileRows = 1;
    int64_t wsBytes = 0;
};

SoftMaxPlan make_softmax_plan(const at::TensorOptions &options, int64_t S)
{
    constexpr int64_t kChunk = 12288;
    constexpr int64_t kMaxRows = 128;
    constexpr int64_t kWsCap = 48 * 1024;   // bufTabZ size in sla_softmax.cpp
    if (S > kChunk) {
        return {at::zeros({8}, options.dtype(at::kByte)), 1, 0};
    }
    int64_t R = kChunk / S;
    if (R < 1) { R = 1; }
    if (R > kMaxRows) { R = kMaxRows; }
    uint32_t maxTmp = 0;
    while (true) {
        std::vector<int64_t> dims{R, S};
        ge::Shape shape(dims);
        maxTmp = AscendC::GetSoftMaxMaxTmpSize(shape, 4, false);
        if (maxTmp > 0 && static_cast<int64_t>(maxTmp) <= kWsCap) {
            break;
        }
        if (R == 1) {
            TORCH_CHECK(false, "softmax tiling: workspace ", maxTmp,
                        " exceeds the 48KB kernel slot for S=", S);
        }
        R /= 2;
    }
    std::vector<int64_t> dims{R, S};
    ge::Shape shape(dims);
    AscendC::tiling::SoftMaxTiling t;
    AscendC::SoftMaxTilingFunc(shape, 4, maxTmp, t);
    TORCH_CHECK(sizeof(t) <= 256, "SoftMaxTiling larger than the 256B staging slot");
    std::vector<uint8_t> host(256, 0);
    std::memcpy(host.data(), &t, sizeof(t));
    auto cpu = at::from_blob(host.data(), {256}, at::TensorOptions().dtype(at::kByte)).clone();
    auto dev = at::empty({256}, options.dtype(at::kByte));
    dev.copy_(cpu);
    dev.narrow(0, 0, 1).to(at::kCPU);   // E34: tiling visible before launch
    return {dev, R, static_cast<int64_t>(maxTmp)};
}

const SoftMaxPlan &cached_softmax_plan(const at::Tensor &ref, int64_t S)
{
    static std::mutex mtx;
    static std::map<std::pair<int, int64_t>, SoftMaxPlan> cache;
    const std::pair<int, int64_t> key{ref.get_device(), S};
    std::lock_guard<std::mutex> lock(mtx);
    auto it = cache.find(key);
    if (it == cache.end()) {
        it = cache.emplace(key, make_softmax_plan(ref.options(), S)).first;
    }
    return it->second;
}
```

调用点：

```cpp
    const int64_t outHalf = (p.scalar_type() == at::kHalf) ? 1 : 0;
    const SoftMaxPlan &plan = cached_softmax_plan(p, S);
    int32_t bd = 8;
    EXEC_KERNEL_CMD(sla_softmax, bd, sp, pp, np, plan.tiling, rows, S, blkq, outHalf,
                    plan.tileRows, plan.wsBytes);
```

### 变体：sla_fmap mode-0 复用同一 SoftMax 计划（D≤128）

同一轨迹的余量轮把同一结构复用到 `sla_fmap` 的 mode-0（对最后一维做 softmax，D≤128）：tile 行数 R 取 host 计划的 `tileRows`，不足 R 行的尾 tile 用 `Duplicate` 补零到 R×D，再调用同一个 `SoftMax<float>`，最后 `CopyOut2D` 只写 `rt` 行。

```cpp
const int32_t R = static_cast<int32_t>(tileRows);
for (int64_t t0 = blk * R; t0 < rows; t0 += step * R) {
    const int32_t rt = static_cast<int32_t>((rows - t0 > R) ? R : (rows - t0));
    CopyIn2D(sBuf, gX, t0 * D, rt, D, 0);
    if (rt < R) {
        Duplicate(sBuf[rt * D], 0.0f, (R - rt) * D);
    }
    PipeBarrier<PIPE_ALL>();
    SoftMax<float>(work, sBuf, ws, st, si);
    PipeBarrier<PIPE_ALL>();   // V-pipe result visible to the MTE3 copy-out
    CopyOut2D(gO, work, t0 * D, rt, D, 0, 0);
    PipeBarrier<PIPE_ALL>();
}
```

host 侧复用 `cached_softmax_plan(out, dd)`（按 (device,D) 缓存），elu/relu 两个 mode 逐字节不变。直检探针覆盖 D=32/48/64/80/96（`maxabs ≤2.4e-7`，case0 row-sum min/max/mean=1.000000），D=128 由全量精度兜底。

### 路线 B：完整代码位置

路线 B 的 before/after 与列掩码实现已逐字内联在上文「解决配方 → 路线 B」；`WholeReduceMaxRows`/`CompactPairMax` 的 pair 布局实现见 [pb_183](../compilation/pb_183_dav_m200_wholereducemax_dstrepstride_unit_is_a_p.md)。三个同文件 helper 的完整定义也从同一 trace（`halo_attention.cpp`，锚点 #303/#466）逐字补录如下：

```cpp
// dav-m200 errata: Exp(dst, src, n) silently drops lanes when n > 384 (those
// lanes keep their input).  Every Exp therefore runs in <=128-element chunks.
__aicore__ inline void ExpChunk(const LocalTensor<float> &dst, const LocalTensor<float> &src,
                                int32_t n)
{
    for (int32_t off = 0; off < n; off += 128) {
        const int32_t m = (n - off < 128) ? (n - off) : 128;
        AscendC::Exp(dst[off], src[off], m);
    }
}

// FP32 <-> FP16 single rounding (RNE)
__aicore__ inline void RoundFp16Chunked(const LocalTensor<float> &x, const LocalTensor<half> &h, int32_t n)
{
    for (int32_t off = 0; off < n; off += BF_CHUNK) {
        const int32_t m = (n - off < BF_CHUNK) ? (n - off) : BF_CHUNK;
        Cast(h, x[off], RoundMode::CAST_NONE, m);
        Cast(x[off], h, RoundMode::CAST_NONE, m);
    }
}

__aicore__ inline void WholeReduceSumRows(const LocalTensor<float> &dst, const LocalTensor<float> &src,
                                          int32_t rows)
{
    WholeReduceSum(dst, src, static_cast<int32_t>(64), rows, 1, 1, 8);
}
```

（说明：`RoundFp16Chunked` 依赖同文件常量 `BF_CHUNK = 512`；路线 B 的 after 代码直接调用以上三个 helper，现已完整可复用。）


## 设计决策

- 移植 L4#18 SelfAttention 的 `sa_softmax` 已验证结构，而不是继续修自研 WholeReduce：后者在本 trace 的两轮尝试均精度红（H1/H1fix：WholeReduce 批归约的 dst 布局/成对写与精度不匹配，已回退）。
- 路线 B 与 H1/H1fix 的关系：H1/H1fix 失败的是**未处理 pair 布局**的批归约（`ORDER_ONLY_VALUE` 双槽重叠或 stride 单位写错）；同平台另一条轨迹在改用 `ORDER_VALUE_INDEX` 对 + `GatherMask` 去交织后 50/50（路线 B），因此不能把 H1/H1fix 的失败外推到整个 WholeReduce 路线。
- 路线 B 为什么可行：`ORDER_ONLY_VALUE` 在 dav_m200 上仍双槽重叠（见 [pb_183](../compilation/pb_183_dav_m200_wholereducemax_dstrepstride_unit_is_a_p.md)），`ORDER_VALUE_INDEX` 对 + `GatherMask` 模式 1 是无标量循环的可用快路径；`WholeReduceSum` 探针与逐行 `ReduceSum(count=64)` 逐位相等（16/16），所以 sum 侧可以直接用整块归约。
- 两条路线的选取：路线 A 默认优先（host tiling 计划成熟、kernel 最简）；路线 B 在需要保留自研 mask/分块布局或高阶 API 的 workspace/tiling 约束不适用时使用。两条路线都属 `recommended_fastpath`，但适用形态不同，不要在同一条 softmax 链里混用。
- 掩码语义保持 #101 的「nvalid 前缀 + 有限 -1e30」：`SoftMax` 之前对无效列 `Duplicate(kMaskNeg)`，无效列 `exp` 下溢到 0；`limit` 每 query block 读一次。
- tiling 用 256B device 块 + kernel `DataCopy + GetValue` unpack：与 #18 的 lines 407–417 同型；host 只做 tiling/layout，无原生数学。
- workspace 上限 48KB：`make_softmax_plan` 从 `R=kChunk/S` 起逐次减半，直到 `GetSoftMaxMaxTmpSize ≤ 48KB`；S 极大时 fail-loud。
- E34 缓存：按 (device,S) 缓存 plan；首次建计划后 `dev.narrow(0,0,1).to(at::kCPU)` 做一次同步，保证 tiling 对 kernel 可见。
- streaming 分支保持 R3 原样（逐字节一致），不在本轮混入第二个假设。
- 路线 B 保留 fp16 减法语义：文件内既有注释记录（先前探针验证）vendor fp16 softmax 的 max 减法在 fp16 中完成、exp/sum/div 在 fp32、末尾一次 fp16 舍入；本卡沿用该语义并用 `RoundFp16Chunked` 实现，未在本线程重新独立证明。

## 系统信息

- 工具链：CANN 9.0.0，`SOC_VERSION=Ascend310P3`，`bash build.sh`。
- 平台：Ascend310P3（dav-m200），8 AIV，UB 256KB（预留 248KB）；`kChunk=12288`。
- 相关文件：`op_kernel/sla_softmax.cpp`、`op_host/sla_host.cpp`（`SoftMaxPlan`/`make_softmax_plan`/`cached_softmax_plan`）、`activation/softmax.h`、`activation/softmax_tiling.h`。
- 复现/验证：`perf/101_SlaFwd/opt_iter_rw2/`（precision 50/50、determinism、performance_corrected、ref_artifact_report）。
- 路线 B 相关文件：`310P/L4/50_HaloAttention/op_kernel/halo_attention.cpp`（`HaloAttn` 的 softmax 段与 helper）；`op_host/halo_attention.cpp`（权重预处理缓存、attn 输出直接 fp16 写回）；头文件 `kernel_operator_vec_reduce_intf.h`、`kernel_operator_vec_gather_mask_intf.h`、`kernel_operator_vec_brcb_intf.h`。
- 路线 B 复现/验证：310P HaloAttention 优化会话的 15 例性能门与全量精度。

## 预防

- 用高阶 API 前先确认它的 c1 约束：workspace 上限、tiling 块大小、S/M 的形状语义（`srcM/srcK/oriSrcM/oriSrcK`）。
- tiling 必须在 host 生成并做 E34 同步；kernel 侧 unpack 的 256B 拷贝要与 tiling 结构体大小对齐。
- 掩码语义要与 golden 对齐：哨兵用有限 -1e30，不用 -inf（`Exp(-inf)=NaN`）。
- 先跑单例 smoke/直测（tiled+streaming），再跑全量精度。
- 路线 B：写行归约前先用最小 probe 验证目标 API 的输出布局（槽位、stride 单位、repeat 语义）；热循环里出现 `GetValue`/`SetValue`/`VSyncScalar` 时，先怀疑同步次数与行数的乘积；part-chunk 掩码优先用列向量乘加（一次处理所有行），不要逐行 `Duplicate`；`Exp` 在 dav_m200 上按 ≤128 lane 分块调用。

## 验证信号

### 路线 A（SlaFwd / CANN 9.0.0，既有轨迹）

- RW2 全量精度 50/50、确定性 5/5（三跑 bit-exact，case0/2/16/17/40）（来源平台：310p；证据等级：tool_observed）。
- RW2 主轮固定 13 例逐例 asc 改善（vs R3）：case0 −10.7%、case1 −11.2%、case2 −14.1%、case3 −18.4%、case5 −21.3%、case7 −10.9%、case12 −12.2%、case16 −8.2%、case17 −18.7%、case24 −14.4%（来源平台：310p；证据等级：tool_observed）。
- 相对 R3 路线（同算子、同一 corrected ref 表、13 例、来源平台 310p）asc 改善 +14.36%；稳定 11 例子集同步提升（case40/46 的 ref 为 provisional）（来源平台：310p；证据等级：tool_observed）。
- 隔离重测：case37 取 3 次可信值中位、case40 取 2 次可信值中位（剔除 1 次截断）、case46 取 3 次中位，均用于 corrected 表（来源平台：310p；证据等级：tool_observed）。

- fmap mode-0 复用同一 SoftMax 计划后（SlaFwd，D≤128）：直检 D=32/48/64/80/96 全部通过、`maxabs ≤2.4e-7`；case0 `row-sum min/max/mean=1.000000`、`maxabs 1.192e-07`；D=128（case21）由全量精度 PASS（来源平台：310p；证据等级：tool_observed）。
- 余量轮 3 轮固定 13 例 gate：相对上一轮路线（同算子、同一 corrected ref 表）的 13 例 geomean 增益为 +8.93% / +9.25% / +9.09%（中位 +9.09%，散布 0.289%）；逐例 asc 改善 case0 −20.8%、case7 −24.4%、case12 −17.8%、case2 −16.0%，elu/relu 例（3/5/16/46）基本不变（来源平台：310p；证据等级：tool_observed）。

### 路线 B（HaloAttention / CANN 9.0.0，本 trace 增补）

- kernel 画像：`halo_attn` 占该 case 总 kernel 时间约 74%（4 次运行合计）（来源平台：310p；证据等级：tool_observed）。
- 同一 15 例样本、同一参照路线（golden 最快拼接）、平台 310p：向量化后的 geomean speedup 相对向量化前提升约 58%（本 trace 单次 gate 采样，不能当作跨算子通用预期）（来源平台：310p；证据等级：tool_observed）。
- 向量化后全量精度 50/50 PASS（来源平台：310p；证据等级：tool_observed）。
- 行归约 API 对照：`WholeReduceSum` 与逐行 `ReduceSum(count=64)` 16/16 逐位相等（来源平台：310p；证据等级：tool_observed）；`WholeReduceMax(ORDER_ONLY_VALUE)` 与逐行 `ReduceMax` 0/16 相等、改用 `ORDER_VALUE_INDEX` 对 + `GatherMask` 后 rows=9/16/49/64 全等（来源平台：310p；证据等级：tool_observed）。

## 性能影响

### 路线 A（同算子、同一 corrected ref 表、平台 310p）

- 同一算子内部、同一 corrected ref 表：RW2 相对 R3 路线的 13 例 geomean 提升 +14.36%；稳定 11 例子集同步提升（来源平台 310p）。
- 收益来自 tiled 路径（10 个 tiled case 的 asc 相对 R3 改善 8.9–27.1%）；streaming（case46）相对 R3 基本不变（来源平台 310p）。
- case40/46 的 ref 为 R2-quick provisional；若改用 detailed profiler 值，13 例 geomean 会变化，不作为 gate。

### 路线 B（同算子、同一 15 例样本、平台 310p）

- 相对向量化前路线（同算子、同一 15 例样本、参照路线=golden 最快拼接）geomean 提升约 58%；单次 gate 采样，只作相对指示（来源平台 310p）。
- 该 case 内 `halo_attn` 在向量化前占总 kernel 时间约 74%；向量化后同一 15 例样本中仍以 attention 为主，但占比与绝对开销均下降（来源平台 310p）。
- 同轮还加了权重预处理缓存（3 份转置+pad 按源张量 data_ptr + 形状/dtype/device 键控）与 attn 输出直接 fp16 写回（省一次 host cast）；本 trace 未对这两项做单变量剥离，也未观察到该缓存的跨 case 碰撞（全量 50/50）。

## 失效边界

- 只验证了 dav-m200 + CANN 9.0.0；其它 SoC 的高阶 SoftMax 支持/tiling 未验证，推断可迁移但需重测。
- 48KB workspace 上限：S 越大，可用 tileRows 越小（S=10880 时 R=1）；S>12288 走 streaming，未受益。
- 掩码语义依赖 `nvalid` 前缀与 `-1e30` 哨兵；若 golden 改成别的 mask 语义需重验。
- 未决项：streaming 路径的逐行标量读回仍是基线遗留（case46），未在 RW2 处理。

- fmap 变体的边界：D>128 未做直检探针（D=128 由全量精度覆盖）；`tileRows` 受 48KB SoftMax workspace 约束，D 越大可批行数越少；elu/relu 分支不参与该计划。

- 路线 B 的边界：只在 Ascend310P3/dav_m200 上验证；其他 SoC 的 `Brcb`/`GatherMask`/`WholeReduce*` 语义未验证；行宽固定为 64（一个 repeat）且 rows≤64，更宽的行需要多 repeat 与不同的列掩码组织，未验证；`Brcb` 的 repeat 数按 `(rows+7)/8` 向上取整，rows 不是 8 的倍数时末尾 repeat 会读到 compact 向量之外的槽位，本实现依赖 TBuf 大小与 32B 对齐的上界，未做严格的尾部裁剪验证；文件内“vendor fp16 softmax 减法在 fp16 完成”的依据是既有注释与先前探针记录，本 trace 只做了 CPU 模拟对照，未重新对 vendor 全量扫描。
- 路线 B 未决项（优先）：`Exp` 在 n>384 时静默丢 lane 的 errata 未在本 trace 独立复现；下一步用最小 probe 扫 n=64/128/256/384/512 的输出，把分块阈值与硬件语义确认到指令级。

## 坏实践

- 继续在自研逐行链上打补丁（R5/R6 只换 Gather 形态，收益 <1%）。
- 用 WholeReduce 三段批量归约替换（H1/H1fix 精度红，两击停线）。
- 把 H1/H1fix 的失败外推到“已用 `ORDER_VALUE_INDEX` 对 + `GatherMask` 去交织”的路线 B；两者不是同一实现，路线 B 已在本 trace 验证 50/50。
- 把 streaming 分支也一起改（本轮只动 tiled，避免混入第二假设）。
- 路线 B：在逐行循环里调用 count 模式归约并读回标量，同步开销随行数线性放大；只优化 cube/搬运而忽略 softmax 行归约；把 softmax 的 fp32/fp16 舍入语义随手改动（golden 对 fp16 与 bf16 的舍入点不同，改动会带来 1 ulp 级别的系统性偏差）。

## 误诊

- 曾以为 R6 的 case17 是「−41.85% 大收益」；同一二进制 smoke wall 与它矛盾，实际是 msprof quick 截断伪值。
- 曾以为改整块 Gather 广播就能解决 softmax（R6 实测 case7 回退 9%）。
- 路线 B：最初把 geomean 低归因于 projection GEMM 或搬运；按 kernel 画像后才发现 `halo_attn` 占 74%，而 projection 已接近硬件吞吐。另有一个中途误判：认为向量化后仍有 1 ulp 差异是求和顺序导致，实际是行 max 的双槽重叠（见 [pb_183](../compilation/pb_183_dav_m200_wholereducemax_dstrepstride_unit_is_a_p.md)）。
