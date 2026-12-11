---
type: "Runbook"
title: "逐行 kernel 2D 行批处理替代逐行发射"
description: "把 fmap/rowdot/div/qpad/fuse 的逐行循环改为 R×D 2D 搬运与整块向量运算，消除每行发射与 barrier。"
tags: [task.optimization, topic.data_movement.data_copy, topic.implementation.synchronization]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-07T02:23:26Z'
platforms: [310p]
---
# 逐行 kernel 2D 行批处理替代逐行发射
## 现象

SlaFwd 在 Ascend310P3（dav-m200，CANN 9.0.0）上的入口画像显示：小/中例由「逐行 streaming kernel」主导。case0（fp16，`[1,6,1023,64]`）的行类 kernel 占 81.7%；case3/7 的 asc 时间随行数线性增长（入口画像）。这些 kernel 的实现是典型的逐行循环：

```cpp
for (int64_t r = blk; r < rows; r += step) {
    CopyIn(row, gX, r * D, D);
    PipeBarrier<PIPE_ALL>();
    // 每行：归约 / 向量运算 / 标量读回
    ...
    PipeBarrier<PIPE_ALL>();
    CopyOut(gO, row, r * D, D);
    PipeBarrier<PIPE_ALL>();
}
```

每行一次 `CopyIn`/`CopyOut`、每行多次 `PipeBarrier`、每行一次小向量发射；行数一大，固定开销线性累积。

同 nugget 的另一条 310P 轨迹（OptimizedFlashAttention 的 `OfaSoftmax`，CANN 9.0.0）是「行批处理摊薄同步」的变体：原实现一次处理一个 query 行，每行 5 次 `PipeBarrier<PIPE_ALL>`、2 次 V→S 事件同步（`ReduceMax`/`ReduceSum` 后各一次）和 2 次标量 `GetValue`；sq 行就是 sq 倍同步。改为 sq 行按 G 行一组批处理后，组内向量 op 连续执行，两次 max/sum 的 V→S 同步从「每行一次」降为「每组一次」。

## 适用场景

- 工程形态：kernel 直调（Ascend C 自定义 kernel）。
- API 路径：`CopyIn2D`/`CopyOut2D`（`DataCopyParams` 的 blockCount/blockLen/stride）、整块 `Sub/Exp/Div/Maxs/Add`、`ReduceMax`/`ReduceSum`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：operator_family（行独立 kernel 的通用批处理模式）。
- 路线优先级：recommended_fastpath。
- 不适用/未验证：行之间有依赖（跨行归约/扫描）的 kernel；D 不是 32B 倍数且无法 pad 的情况未验证。
- 310P 补充变体（CANN 9.0.0）：Ascend310P3（dav-m200）+ CANN 9.0.0；kernel 直调，Level-2 `ReduceMax`/`ReduceSum`、`VSyncScalar`（HardEvent::V_S）；适用粒度 `same_operator`；路线 `recommended_fastpath`（softmax 占主导的 shape）；当 rope 等其他内核主导时，本优化的整体收益被吃掉。不适用：skvP 很大导致 G=1 的 shape 收益有限；其他平台未验证。

## 根因

逐行循环的根因是「按行发射」：
- 每次 `CopyIn`/`CopyOut` 只搬 D 个元素（D≤128），MTE 事务小、次数多；
- 每个向量 op 只覆盖一行（≤128 lane），大量时间花在发射/地址计算而不是计算；
- 每行之间的 `PipeBarrier<PIPE_ALL>` 把流水线打断，无法重叠。

行独立 kernel（fmap 的逐行 softmax/elu/relu、div、qpad、fuse、rowdot）在数学上允许把 R 行拼成一个 R×D tile 一次处理。把「行循环」改成「tile 循环」后，MTE 搬运变成 2D 连续块，向量 op 覆盖 `rt*D` 个元素，屏障只在 tile 边界出现。

310P 变体根因：行批处理的收益不只来自 2D 搬运，也来自「固定同步次数 / 行数」的摊销。原实现每行的同步次数固定为 `PIPE_ALL`×5 + `V_S`×2；把 G 行合成一个组 tile 后，组内向量 op 同管道有序、不再插 `PIPE_ALL`，整组 Reduces 之后只做一次 `VSyncScalar()`，同步次数从每行一次降为每组一次。归约仍逐行调用（softmax 的每行最大/和不能跨行混合），收益来自同步提升与向量 op 批处理。

## 解决配方

把逐行 `CopyIn`/向量/`Barrier` 循环改成 R×D 2D 搬运 + 整块向量运算；下面是 `sla_fmap` 的完整 before/after。

## 完整代码（before/after：sla_fmap）

### before（逐行）

```cpp
extern "C" __global__ __aicore__ void sla_fmap(
    GM_ADDR xGm, GM_ADDR outGm, int64_t rows, int64_t dd, int64_t mode)
{
    GlobalTensor<float> gX;
    GlobalTensor<float> gO;
    gX.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(xGm));
    gO.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(outGm));

    TPipe pipe;
    TBuf<TPosition::VECCALC> bRow;
    TBuf<TPosition::VECCALC> bT;
    TBuf<TPosition::VECCALC> bW1;
    TBuf<TPosition::VECCALC> bW2;
    TBuf<TPosition::VECCALC> bRed;
    const int32_t D = static_cast<int32_t>(dd);
    const int32_t DP = (D + 63) / 64 * 64;
    pipe.InitBuffer(bRow, 128 * sizeof(float));
    pipe.InitBuffer(bT, 128 * sizeof(float));
    pipe.InitBuffer(bW1, 128 * sizeof(float));
    pipe.InitBuffer(bW2, 128 * sizeof(float));
    pipe.InitBuffer(bRed, 1024);
    LocalTensor<float> row = bRow.Get<float>();
    LocalTensor<float> t = bT.Get<float>();
    LocalTensor<float> w1 = bW1.Get<float>();
    LocalTensor<float> w2 = bW2.Get<float>();
    LocalTensor<float> red = bRed.Get<float>();

    const int64_t step = static_cast<int64_t>(GetBlockNum());
    for (int64_t r = static_cast<int64_t>(GetBlockIdx()); r < rows; r += step) {
        CopyIn(row, gX, r * D, D);
        PipeBarrier<PIPE_ALL>();
        if (mode == 0) {
            if (DP > D) {
                Duplicate(row[D], -3.0e38f, DP - D);
                PipeBarrier<PIPE_V>();
            }
            ReduceMax(red, row, w1, DP);
            SetFlag<HardEvent::V_S>(0);
            WaitFlag<HardEvent::V_S>(0);
            const float mx = red.GetValue(0);
            Adds(row, row, -mx, DP);
            PipeBarrier<PIPE_V>();
            Exp(row, row, DP);
            PipeBarrier<PIPE_V>();
            ReduceSum(red[8], row, w1, DP);
            SetFlag<HardEvent::V_S>(0);
            WaitFlag<HardEvent::V_S>(0);
            Duplicate(w2, red.GetValue(8), DP);
            PipeBarrier<PIPE_V>();
            Div(row, row, w2, DP);
            PipeBarrier<PIPE_V>();
        } else if (mode == 1) {
            Exp(t, row, D);
            PipeBarrier<PIPE_V>();
            Adds(t, t, -1.0f, D);
            PipeBarrier<PIPE_V>();
            Mins(t, t, 0.0f, D);
            PipeBarrier<PIPE_V>();
            Maxs(w1, row, 0.0f, D);
            PipeBarrier<PIPE_V>();
            Add(row, w1, t, D);
            PipeBarrier<PIPE_V>();
            Adds(row, row, 1.0f, D);
            PipeBarrier<PIPE_V>();
        } else {
            Maxs(row, row, 0.0f, D);
            PipeBarrier<PIPE_V>();
        }
        PipeBarrier<PIPE_ALL>();
        CopyOut(gO, row, r * D, D);
        PipeBarrier<PIPE_ALL>();
    }
}
```

### after（R×D tile，最终验证版）

```cpp
extern "C" __global__ __aicore__ void sla_fmap(
    GM_ADDR xGm, GM_ADDR outGm, int64_t rows, int64_t dd, int64_t mode)
{
    GlobalTensor<float> gX;
    GlobalTensor<float> gO;
    gX.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(xGm));
    gO.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(outGm));

    TPipe pipe;
    TBuf<TPosition::VECCALC> bRow;
    TBuf<TPosition::VECCALC> bWork;
    TBuf<TPosition::VECCALC> bScal;
    TBuf<TPosition::VECCALC> bScratch;
    TBuf<TPosition::VECCALC> bTabZ;
    const int32_t D = static_cast<int32_t>(dd);
    const int32_t DP = RoundUp64(D);
    constexpr int32_t R = 128;    // rows/tile; two R*DP fp32 tiles <= 128 KB at D=128
    pipe.InitBuffer(bRow, R * DP * sizeof(float));      // tile (mode0: rows at stride DP)
    pipe.InitBuffer(bWork, R * DP * sizeof(float));     // per-row broadcast tile
    pipe.InitBuffer(bScal, 2 * R * 8 * sizeof(float));  // row max (slots) + row sum (slots)
    pipe.InitBuffer(bScratch, 1024);                    // Level-2 reduce work buffer
    pipe.InitBuffer(bTabZ, DP * sizeof(uint32_t));      // zero byte-offset table (broadcast)
    LocalTensor<float> sBuf = bRow.Get<float>();
    LocalTensor<float> work = bWork.Get<float>();
    LocalTensor<float> mVals = bScal.Get<float>();
    LocalTensor<float> dVals = bScal.Get<float>();
    dVals = dVals[R * 8];
    LocalTensor<float> scratch = bScratch.Get<float>();
    LocalTensor<uint32_t> tabZ = bTabZ.Get<uint32_t>();

    Duplicate(tabZ, static_cast<uint32_t>(0), DP);

    const int64_t step = static_cast<int64_t>(GetBlockNum());
    const int64_t blk = static_cast<int64_t>(GetBlockIdx());
    for (int64_t t0 = blk * R; t0 < rows; t0 += step * R) {
        const int32_t rt = static_cast<int32_t>((rows - t0 > R) ? R : (rows - t0));
        if (mode == 0) {
            // ---- softmax(row): batched over rt rows, packed at stride DP ----
            CopyIn2D(sBuf, gX, t0 * D, rt, D, (DP - D) * static_cast<int32_t>(sizeof(float)) / 32);
            if (DP > D) {
                for (int32_t t = 0; t < rt; ++t) {
                    Duplicate(sBuf[t * DP + D], -3.0e38f, DP - D);
                }
            }
            PipeBarrier<PIPE_ALL>();
            for (int32_t t = 0; t < rt; ++t) {
                ReduceMax(mVals[t * 8], sBuf[t * DP], scratch, DP);
            }
            PipeBarrier<PIPE_V>();
            // row max broadcast: zero-offset Gather + byte base (no scalar readout)
            for (int32_t t = 0; t < rt; ++t) {
                Gather(work[t * DP], mVals, tabZ, static_cast<uint32_t>(t * 8 * sizeof(float)),
                       static_cast<uint32_t>(DP));
            }
            Sub(sBuf, sBuf, work, rt * DP);   // x - max
            Exp(sBuf, sBuf, rt * DP);
            PipeBarrier<PIPE_V>();
            for (int32_t t = 0; t < rt; ++t) {
                ReduceSum(dVals[t * 8], sBuf[t * DP], scratch, DP);
            }
            PipeBarrier<PIPE_V>();
            for (int32_t t = 0; t < rt; ++t) {
                Gather(work[t * DP], dVals, tabZ,
                       static_cast<uint32_t>(t * 8 * sizeof(float)), static_cast<uint32_t>(DP));
            }
            Div(sBuf, sBuf, work, rt * DP);   // normalise (<=1 ulp vs the old 1/sum Muls)
            PipeBarrier<PIPE_ALL>();
            CopyOut2D(gO, sBuf, t0 * D, rt, D,
                      (DP - D) * static_cast<int32_t>(sizeof(float)) / 32, 0);
            PipeBarrier<PIPE_ALL>();   // MTE3 read of sBuf before next tile's CopyIn overwrites it
        } else if (mode == 1) {
            // ---- elu(x)+1: pure elementwise tile ----
            CopyIn2D(sBuf, gX, t0 * D, rt, D, 0);
            PipeBarrier<PIPE_ALL>();
            Exp(work, sBuf, rt * D);
            Adds(work, work, -1.0f, rt * D);
            Mins(work, work, 0.0f, rt * D);
            Maxs(sBuf, sBuf, 0.0f, rt * D);
            Add(sBuf, sBuf, work, rt * D);
            Adds(sBuf, sBuf, 1.0f, rt * D);
            PipeBarrier<PIPE_ALL>();
            CopyOut2D(gO, sBuf, t0 * D, rt, D, 0, 0);
            PipeBarrier<PIPE_ALL>();
        } else {
            // ---- relu: pure elementwise tile ----
            CopyIn2D(sBuf, gX, t0 * D, rt, D, 0);
            PipeBarrier<PIPE_ALL>();
            Maxs(sBuf, sBuf, 0.0f, rt * D);
            PipeBarrier<PIPE_ALL>();
            CopyOut2D(gO, sBuf, t0 * D, rt, D, 0, 0);
            PipeBarrier<PIPE_ALL>();
        }
    }
}
```

同一轮把 `sla_rowdot`/`sla_div`/`sla_qpad`/`sla_fuse` 也按相同模式改为 `CopyIn2D`/`CopyOut2D` + R×D 整块向量。

## 变体：G≤16 行分组摊薄 V→S 同步（310P OfaSoftmax，CANN 9.0.0）

原实现每个 query 行的同步次数固定：`PIPE_ALL`×5 + `V_S`×2；sq 行就是 sq 倍的同步。新实现：

- 组大小 `G = min(16, 8192 / skvP)`，保证 `g × skvP` 能放进 8192 元素的 tile 缓冲。
- 每组一次 `DataCopy` 载入 g 行，整组做 scale / 尾部 mask / alibi；`ReduceMax`、`ReduceSum` 仍逐行调用，但整组 Reduces 之后只做一次 `VSyncScalar()`。
- 归约结果槽位：max 用 `red_[8*r]`，sum 用 `red_[128 + 8*r]`，步长 8 个 float = 32 B，满足 dst 的 32 B 对齐；并用独立的 `wU_`（256 float）作为 sharedTmpBuffer，避免与结果槽重叠。
- 每行的算术语序与原始逐行路径相同（相同的 `Muls`/`Adds`/`Exp`/`Cast` 顺序），因此数值逐位不变。

为什么背靠背调用 Level-2 reduce 可以共享 work buffer：读 CANN m200 的 count 版 reduce 实现可见，最后一步是 `*dstLocal = *sharedTmpBuffer;`（标量写），前后有内部 `V_S` / `S_V` 事件；每次调用内部已同步，调用按 V 管道顺序发射；独立 work buffer 进一步避免中间结果与 dst 槽别名。

以下为应用全部编辑后的最终代码（逐字取自事件流；`Init` 中新增 `bWork_` / `wU_`；按跨算子纪律删除了 DoTask 顶部一条含绝对耗时估计的原注释，函数体未改）：

```cpp
        pipe_->InitBuffer(bS_, kMaxS * sizeof(float));
        pipe_->InitBuffer(bT_, kMaxS * sizeof(float));
        pipe_->InitBuffer(bRed_, 256 * sizeof(float));
        pipe_->InitBuffer(bWork_, 256 * sizeof(float));
        pipe_->InitBuffer(bH_, kMaxS * sizeof(half));
        pipe_->InitBuffer(bIdx_, kMaxS * sizeof(float));
        pipe_->InitBuffer(bSlope_, 64 * sizeof(float));
        sU_ = bS_.Get<float>();
        tU_ = bT_.Get<float>();
        red_ = bRed_.Get<float>();
        wU_ = bWork_.Get<float>();
        hU_ = bH_.Get<half>();

    GlobalTensor<float> sGM_;
    GlobalTensor<half> oGM_;
    TBuf<TPosition::VECCALC> bS_, bT_, bRed_, bWork_, bH_, bIdx_, bSlope_;
    LocalTensor<float> sU_, tU_, red_, wU_, idx_, slopeU_;
    LocalTensor<half> hU_;
```

```cpp
    // 逐行公式不变（同 op 序列 ⇒ 数值逐位相同），但把 sq 行按 G 行一组批处理：
    // 两次 V→S 同步（max/sum）由每行一次降为每组一次，组内向量 op 同管道有序、
    // 不再插 PIPE_ALL。
    __aicore__ inline void DoTask(int64_t t)
    {
        const int64_t h = t % heads_;
        const float slope = (useAlibi_ != 0) ? slopeU_.GetValue(static_cast<int32_t>(h)) : 0.0f;

        // 组 tile（g*skvP）必须放进 8192 元素的 tile 缓冲；G<=16 使
        // ReduceMax/Sum 的 dst 槽保持 32B 对齐（red_[8*r]）
        int32_t G = static_cast<int32_t>(8192 / static_cast<int32_t>(skvP_));
        if (G > 16) {
            G = 16;
        }
        if (G < 1) {
            G = 1;
        }
        const int64_t sqv = (sqReal_ < sq_) ? sqReal_ : sq_;

        int64_t i = 0;
        for (; i < sqv; i += G) {
            const int32_t g = static_cast<int32_t>((sqv - i < G) ? (sqv - i) : G);
            DoGroup(t, i, g, slope);
        }
        for (; i < sq_; ++i) {   // padded rows: write zeros so the PV stays finite
            Duplicate(sU_, 0.0f, static_cast<int32_t>(skvP_));
            Cast(hU_, sU_, RoundMode::CAST_NONE, static_cast<int32_t>(skvP_));
            VToMte3();
            DataCopyParams dpz;
            dpz.blockCount = 1;
            dpz.blockLen = static_cast<uint16_t>(skvP_ * sizeof(half) / 32);
            dpz.srcStride = 0;
            dpz.dstStride = 0;
            DataCopy(oGM_[t * sq_ * skvP_ + i * skvP_], hU_, dpz);
            PipeBarrier<PIPE_ALL>();
        }
    }

private:
    __aicore__ inline void DoGroup(int64_t t, int64_t i0, int32_t g, float slope)
    {
        const int32_t np = static_cast<int32_t>(skvP_);
        const int32_t n = g * np;
        DataCopyParams dp;
        dp.blockCount = 1;
        dp.blockLen = static_cast<uint16_t>(n * sizeof(float) / 32);
        dp.srcStride = 0;
        dp.dstStride = 0;
        DataCopy(sU_, sGM_[t * sq_ * skvP_ + i0 * skvP_], dp);
        Mte2ToV();
        if (scale_ != 1.0f) {
            Muls(sU_, sU_, scale_, n);
        }
        if (skv_ < skvP_) {
            const int32_t tail = static_cast<int32_t>(skvP_ - skv_);
            for (int32_t r = 0; r < g; ++r) {
                Duplicate(sU_[r * np + static_cast<int32_t>(skv_)], -1.0e4f, tail);
            }
            // Duplicate 的掩码必须在 ReduceMax 前对 V 可见（原实现逐行同款屏障）
            PipeBarrier<PIPE_ALL>();
        }
        if (useAlibi_ != 0) {
            for (int32_t r = 0; r < g; ++r) {
                Adds(tU_[r * np], idx_, -static_cast<float>(i0 + r), np);
                Abs(tU_[r * np], tU_[r * np], np);
                Muls(tU_[r * np], tU_[r * np], -slope, np);
            }
            Add(sU_, sU_, tU_, n);
        }
        for (int32_t r = 0; r < g; ++r) {
            ReduceMax(red_[8 * r], sU_[r * np], wU_, np, false);
        }
        VSyncScalar();
        for (int32_t r = 0; r < g; ++r) {
            Adds(sU_[r * np], sU_[r * np], -red_.GetValue(8 * r), np);
        }
        ExpChunk(sU_, sU_, n);
        for (int32_t r = 0; r < g; ++r) {
            ReduceSum(red_[128 + 8 * r], sU_[r * np], wU_, np);
        }
        VSyncScalar();
        for (int32_t r = 0; r < g; ++r) {
            const float inv = 1.0f / red_.GetValue(128 + 8 * r);
            Muls(sU_[r * np], sU_[r * np], inv, np);
        }
        for (int32_t r = 0; r < g; ++r) {
            Cast(hU_[r * np], sU_[r * np], RoundMode::CAST_NONE, np);
        }
        VToMte3();
        DataCopyParams dph;
        dph.blockCount = 1;
        dph.blockLen = static_cast<uint16_t>(n * sizeof(half) / 32);
        dph.srcStride = 0;
        dph.dstStride = 0;
        DataCopy(oGM_[t * sq_ * skvP_ + i0 * skvP_], hU_, dph);
        PipeBarrier<PIPE_ALL>();
    }
```

## 设计决策

- tile 行数 R=128：两个 `R*DP` fp32 tile 在 D=128 时约 128KB，落在 UB 预算内（库预留后约 240KB）。
- UB 内行距用 padded pitch `DP`（`RoundUp64(D)`），GM 侧行仍是连续 `D`；`CopyIn2D` 的 `dstStride=(DP-D)*4/32` 负责把 GM 连续行铺到 padded pitch。所有行长为 32B 倍数（D%16==0），满足 DataCopy 契约。
- 逐行归约仍保留（`ReduceMax/ReduceSum` 按行调用），但归约结果的广播改为零偏移 Gather（见 [零偏移 Gather 广播卡](hot_loop_getvalue_zero_offset_gather_broadcast.md)），不再每行 `GetValue`。
- 被放弃的做法：一次性把整个 group 的所有行搬进 UB（行数大时超 UB）；R 按 D 自适应缩小是后续可做的调优。
- 310P 变体：G 上限取 16——按 stride-8 的 dst 槽，16 个 max 槽占 [0,128)、16 个 sum 槽占 [128,256)，正好放进 256 float 的 `red_`；G=32 会需要 512 槽或与 sum 槽重叠。G=16 仍把两次同步摊销 16 倍。
- 310P 变体：独立 `wU_` work buffer 而不是复用 `red_[128]`：避免 reduce 内部中间结果与结果槽/源 tile 的任何重叠。
- 310P 变体：仍逐行做 max/sum（而不是整组一次 reduce）：softmax 的每行最大/和不能跨行混合；收益来自同步提升与向量 op 批处理。
- 310P 变体：alibi 路径逐行算 bias 行到 `tU_`，再对整组做一次 `Add`；每行公式 `Adds(tU_[r*np], idx_, -(i0+r))`、`Abs`、`Muls(-slope)` 保持不变。
- 310P 变体：尾部 mask 在 `Duplicate` 后保留一道 `PIPE_ALL`：它是在怀疑阶段加上的，补前补后逐 case 指标无变化（见「误诊」），保留它是为了与原逐行路径的同步纪律一致。
- 两种 tile 粒度的选用：SlaFwd 用 R×D（R=128）2D tile，适合 D 固定且行内存连续的小/中例；OfaSoftmax 变体用 G≤16 行的 1D 连续组 tile（`g*skvP ≤ 8192` 元素），适合行宽大、D 不固定、需要摊薄 V→S 同步的 softmax。不要盲目把 R=128 套到 skvP 大的 shape（会超 tile 预算）。

## 系统信息

- 工具链：CANN 9.0.0，`SOC_VERSION=Ascend310P3`，`bash build.sh`。
- 平台：Ascend310P3（dav-m200），8 AIV，UB 256KB（预留 `TMP_UB_OFFSET=248KB`）。
- 相关文件：`op_kernel/sla_kernels.cpp`（`sla_fmap`/`sla_rowdot`/`sla_div`/`sla_qpad`/`sla_fuse`）。
- 复现/验证：`perf/101_SlaFwd/opt_iter_01/`（smoke、precision、determinism、performance）。
- 310P 变体：Ascend310P3（dav-m200），CANN 9.0.0，`SOC_VERSION=Ascend310P3`；文件 `op_kernel/ofa_attention.cpp`（`class OfaSoftmax`）；构建 `build/` 下 `make -j8`，再 `cp build/ofa_ext*.so ofa_kernel/_kernel.so`；校验 `tools/validate_compose.py --gate-dir 54_OptimizedFlashAttention/perf/gate_compose --impl`，全量精度 `scripts/check_impls.py --cases=...`（npubench-precision/v1 comparator）。

## 预防

- 改造前先确认 kernel 行 independent；行间有依赖的不能批处理。
- 用 padded pitch 时，所有 GM 行长度必须是 32B 倍数（D%16==0）；不满足时 host fail-loud。
- tile 循环的每个 `CopyOut` 后补 `PIPE_ALL`（见 [UB 跨管线同步卡](../precision/shared_ub_cross_pipeline_per_direction_sync.md)）。
- 先做单模式直测（如 `debug_fmap.py --fmap 0/1/2`）再做全量 smoke。
- 310P 变体：同步优化前先用 op_summary 确认目标 kernel 是否真的占主导；否则优化正确但不影响门径。
- 310P 变体：归约类 API 的 dst 槽按 32 B 对齐排布，work buffer 独立分配，避免 API 内部中间结果与结果槽重叠。
- 310P 变体：每次只引入一个机制变更，并对代表 case 做 ≥3 次重复校验。

## 验证信号

- 改造后 fmap mode0/1/2 对参考 `maxabs 5.960e-08 / 5.960e-08 / 0`（来源平台：310p；证据等级：tool_observed）。
- R1 smoke 7 例 `SMOKE_EXIT=0`；全量精度 50/50、确定性 5/5（来源平台：310p；证据等级：tool_observed）。
- R1 相对入口基线（同算子、同一 13 例、来源平台 310p）asc 改善 +44.2%；小/中例相对入口基线 asc 改善 1.4–2.2×（来源平台：310p；证据等级：tool_observed；该 +44.2% 是 R1 组合路线相对入口基线，同时含行批处理与同 V 管屏障去除，未做单变量拆分，不能单独归因给 2D 行批处理）。

310P/CANN 9.0.0 变体（另一条独立轨迹）：

- 恢复 rope 屏障后的构建：case 0/2/3/6/15/20 各 3 次，golden-vs-impl 全部 `maxabs=0.000e+00`（来源平台：310p；证据等级：tool_observed）。
- 全量 npubench（49 例，跳过 golden OOM 的 case45）：优化前后逐 case 的 (PASS/FAIL, matched, maxabs) 元组完全一致，33 PASS / 16 FAIL 的失败集与优化前相同（来源平台：310p；证据等级：tool_observed）。
- 同一次 case20 剖析中，`ofa_softmax` 约为 `ofa_rope` 的 0.18×（参照=同一构建的 rope 内核；来源平台：310p；证据等级：tool_observed）。
- 12 例代表集门径 geomean 0.27×（相对同一最快忠实拼接参考 compose，12/12 有效），与优化前的 0.30× 基本持平（来源平台：310p；证据等级：tool_observed）。

## 性能影响

- 同一算子内部、同一 13 例口径：相对入口基线，R1 的 asc 改善 +44.2%（来源平台 310p；组合路线收益，未单变量拆分）。
- 收益集中在行数多、行 kernel 占比高的小/中例；大盘例（GEMM/host 占比高）提升有限，case17/40 的 asc 甚至因 softmax Gather 开销略升 2–3%（后续轮次修正）。
- 310P 变体：同一算子内相对代价——case20 同一次剖析中 `ofa_softmax` 约为 `ofa_rope` 的 0.18×（参照=同一构建的 rope 内核，310P）；本优化把 softmax 从主项降为次项，但门径仍由 rope 主导。12 例门径 geomean 0.27×（相对同一最快忠实拼接参考，310P），与优化前 0.30× 基本持平——本优化单独不足以改变门径结论。

## 失效边界

- 只验证了 dav-m200 + CANN 9.0.0；其它 SoC 的 DataCopy 粒度与 UB 预算未验证，推断可迁移。
- 要求 D%16==0（32B 行对齐）；D=32/48/64/96/128 已验证。
- 行之间有依赖的 kernel（扫描、跨行归约）不适用。
- 未决项：R 的自适应（按 UB 预算取更大/更小的 tile）未做；D=128 时 R=128 的 UB 余量较小，可进一步压测。
- 310P 变体：本优化不改变门径结果（仍由 rope 主导）；在 rope-bound 的 shape 上单独做 softmax 分组不足以过门。G≤16 且组 tile ≤8192 元素；skvP>512 时 G 更小，摊销变弱。只在 310P 验证。
- 310P 变体未决项（优先）：把 rope 成本按「按 position 复用」落地后（见 [按序列位缓存 cos/sin 并让 q/k 共享搬运](cache_position_coefficients_across_shared_inputs.md)），再重测本变体的整体收益；对 alibi+tail 同时出现的组做 ≥3 次重复逐位校验（当前代表 case 覆盖有限）。

## 坏实践

- 只把 `CopyIn` 换成 `CopyIn2D` 而仍按行发射向量 op：收益有限，且容易在行距/stride 上出错。
- tile 内每行一个 `PipeBarrier`：把批处理收益又打回去。
- 用 padded pitch 但不 pad 尾行/尾列：会读到 UB 垃圾。
- 310P 变体：把 softmax 分组与 rope 屏障删除放在同一次构建里验证，导致错误归因困难；应一次只改一个机制。
- 310P 变体：用单次 validate 中「某个 case 恰好通过」判断 bit-exact；该路径的失败是间歇性的，必须重复跑。

## 误诊

- 首版以为「只要加 `CopyIn2D` 就快」，但 fmap 的 elu/relu 仍整块错乱；实际是 CopyOut 后缺 `PIPE_ALL`（见 [UB 跨管线同步卡](../precision/shared_ub_cross_pipeline_per_direction_sync.md)）。
- 曾把 case17 在 R1 的轻微退化归因于批处理本身；实际是大 S 下 softmax 的逐行 Gather 广播开销占比更高。
- 310P 变体第一次改造后的构建在 case6 出现单行错值，曾归因于「skv<skvP 的尾部 `Duplicate` 缺少 `PIPE_ALL`」并补上屏障；但补屏障前后 16 个失败 case 的逐 case 指标完全相同，说明该屏障不是原因。真正错误来自同期删除的 rope 屏障（见 [同 V 管冗余 PipeBarrier 可去除](same_v_pipe_redundant_pipebarrier_removal.md) 的反例）。该误诊属 agent_reported 假设，最终被开关隔离证伪。
- 310P 变体另一误诊：把旧 `precision/optimizedflashattention_precision.json` 的 49/49 当成当前基线，误以为新构建产生了 16 例精度回归；实际该 JSON 来自更早的实现代际，正确基线是同代构建的逐 case 日志。
