---
type: "Runbook"
title: "按序列位缓存 cos/sin 并让 q/k 共享搬运"
description: "逐行重复搬入和展开相同 cos/sin 会拖慢小行宽 Vector kernel；按序列位缓存并在 q/k 间共享可减少 GM→UB 事务。"
tags: ["task.optimization", "topic.data_movement.data_copy", "topic.memory", "topic.implementation.pipeline", "topic.performance.optimization.optimization_overview"]
status: stable
sources: []
created_at: "2026-08-14T03:54:37Z"
updated_at: '2026-12-07T10:00:00Z'
platforms: ["a3", "310p"]
aliases: ["q_k_share"]
---

# 按序列位缓存 cos/sin 并让 q/k 共享搬运

## 现象

正确性冻结后，profiling 显示目标 Vector kernel 的主要时间仍耗在逐行重复搬入和展开 cos/sin；源码先完整处理 q，再完整处理 k，相同序列位置的只读系数被多次搬运。

同 nugget 的另一条 310P 轨迹（OptimizedFlashAttention 的 `OfaRope`，CANN 9.0.0）表现为核内重复计算而非 GM 重复搬运：kernel 按行序 (b, n, s) 处理，每行按 `row % sq` 重算一遍 degree-19 Taylor sin/cos；同一 position 的系数被 b·n 个 head 各算一次（case20 b·n=16，即 16× 冗余），`ofa_rope` 约为刚做过行分组的 `ofa_softmax` 的 5.4×。改造为「按 position 算一次 sin/cos，再对 r≡s(mod sq) 的行施用」后，5 个代表 case 逐位不变。

## 适用场景

- 工程形态：classic Ascend C 直调 kernel 的同负载性能评测。
- API 路径：`EnsureCosSinLoaded`、`cachedS_`、`TQue`、`TBuf` 所在的 kernel、host 或构建接口链。
- 验证平台与版本：平台 a3；CANN：unknown。
- 适用粒度：`operator_family`，只迁移卡内同一机制，不外推到未验证 dtype、layout 或执行路径。
- 路线优先级：`recommended_fastpath`。
- 不适用/停止边界：错误信号、API 契约或数据路径与本卡不一致时停止套用；修复后未闭合原信号则回到根因诊断。
- 310P 补充（CANN 9.0.0）：Ascend310P3（dav-m200）+ CANN 9.0.0；kernel 直调，`OfaRope::Process/ComputeSinCos/DoApply`；适用粒度 `same_operator`；路线 `recommended_fastpath`（正确性已验证，性能收益未验证）；不适用：`skv≠sq` 未验证（冻结 golden 对 q/k 都使用长度 sq 的 position_ids）。

- 310P per-shape 表缓存补充（CANN 9.0.0）：Ascend310P3（dav-m200）+ CANN 9.0.0，kernel 直调 + host 可选输入；适用粒度 `operator_family`（固定 position_ids / 固定 alibi 参数的 attention）；路线 `recommended_fastpath`；不适用：position_ids 随请求变化（非 arange）或 alibi slopes 动态变化的模型、显存不足以缓存 GB 级 bias 的场景。

## 根因

原路径每处理一行输入就执行两次 cos/sin GM→UB 搬入和一次展开；q、k 分成两个全量循环，使相同行索引的系数至少重复一次。layout=0 下相邻 head 的 `s` 还相同，重复次数进一步增加。固定行宽很小时，DMA 发起、队列交接和展开开销无法被足够计算掩盖。把 `cosFullF/sinFullF` 留在 TBuf 中，以 `cachedS_` 只在 `s` 变化时重载，并在同一行循环中先后计算 q/k，可同时消除跨 head 与 q/k 的冗余系数事务。

310P 补充：q 的 RoPE 行数 = b·n·sq，k = b·n·skv；不同 sin/cos 值只有 sq×d2 个，原实现却算了 b·n·sq×d2 个，冗余因子 b·n。行序 (b,n,s) 意味着 position = row % sq，因此所有 position 为 s 的行正是 r = s, s+sq, s+2·sq, …。这与 a3 卡的「GM 重复搬运」是同一「按序列位只算/搬一次系数」根因的核内计算形态。

## 解决配方

### before

- path: `operators/apply_rotary_pos_emb/apply_rotary_pos_emb.asc`
- symbol: `KernelApplyRotaryPosEmb<T>`
- claim: q/k 分两个循环，每个 ComputeRow 都重新搬入、Cast 和展开 cos/sin

```cpp
template <typename T>
class KernelApplyRotaryPosEmb {
public:
    __aicore__ inline KernelApplyRotaryPosEmb() {}

    __aicore__ inline void Init(GM_ADDR query, GM_ADDR key, GM_ADDR cos, GM_ADDR sin,
                               GM_ADDR queryOut, GM_ADDR keyOut,
                               uint32_t totalRows, uint32_t headDim,
                               uint32_t rowsPerBlock, uint32_t layout, uint32_t rotaryMode,
                               uint32_t seqLen, uint32_t numHeads) {
        D_ = headDim;
        halfD_ = headDim / 2;
        layout_ = layout;
        mode_ = rotaryMode;          // 0 = half, 1 = interleaved
        seqLen_ = seqLen;
        numHeads_ = numHeads;

        uint32_t blockIdx = GetBlockIdx();
        uint32_t startRow = blockIdx * rowsPerBlock;
        if (startRow >= totalRows) {
            rowCount_ = 0;
            startRow_ = 0;
        } else {
            startRow_ = startRow;
            uint32_t remaining = totalRows - startRow;
            rowCount_ = (rowsPerBlock < remaining) ? rowsPerBlock : remaining;
        }

        // 32B-aligned allocation counts (padding tail never read).
        constexpr uint32_t alignT = 32 / sizeof(T);      // 16 fp16/bf16, 8 fp32
        constexpr uint32_t alignF = 32 / sizeof(float);   // 8
        DAlignT_ = (headDim + alignT - 1) / alignT * alignT;
        DAlignF_ = (headDim + alignF - 1) / alignF * alignF;
        halfDAlignT_ = (halfD_ + alignT - 1) / alignT * alignT;
        halfDAlignF_ = (halfD_ + alignF - 1) / alignF * alignF;

        // GM buffers (per-core row range for q/k; full cos/sin).
        qGm.SetGlobalBuffer((__gm__ T*)query + (uint64_t)startRow_ * headDim,
                            (uint64_t)rowCount_ * headDim);
        kGm.SetGlobalBuffer((__gm__ T*)key + (uint64_t)startRow_ * headDim,
                            (uint64_t)rowCount_ * headDim);
        qOutGm.SetGlobalBuffer((__gm__ T*)queryOut + (uint64_t)startRow_ * headDim,
                               (uint64_t)rowCount_ * headDim);
        kOutGm.SetGlobalBuffer((__gm__ T*)keyOut + (uint64_t)startRow_ * headDim,
                               (uint64_t)rowCount_ * headDim);
        cosGm.SetGlobalBuffer((__gm__ T*)cos, (uint64_t)seqLen * halfD_);
        sinGm.SetGlobalBuffer((__gm__ T*)sin, (uint64_t)seqLen * halfD_);

        // UB buffers (per-row compute; all initialized always to avoid conditional-Init hazard).
        pipe.InitBuffer(inQueueX, 1, DAlignT_ * sizeof(T));
        pipe.InitBuffer(inQueueCos, 1, halfDAlignT_ * sizeof(T));
        pipe.InitBuffer(inQueueSin, 1, halfDAlignT_ * sizeof(T));
        pipe.InitBuffer(outQueueY, 1, DAlignT_ * sizeof(T));
        pipe.InitBuffer(xFp32Buf, DAlignF_ * sizeof(float));
        pipe.InitBuffer(cosHalfFBuf, halfDAlignF_ * sizeof(float));
        pipe.InitBuffer(sinHalfFBuf, halfDAlignF_ * sizeof(float));
        pipe.InitBuffer(cosFullFBuf, DAlignF_ * sizeof(float));
        pipe.InitBuffer(sinFullFBuf, DAlignF_ * sizeof(float));
        pipe.InitBuffer(rotFBuf, DAlignF_ * sizeof(float));
        pipe.InitBuffer(mulFBuf, DAlignF_ * sizeof(float));
        pipe.InitBuffer(yFp32Buf, DAlignF_ * sizeof(float));
        // interleaved offset/sign tables (built once; used only in interleaved mode).
        pipe.InitBuffer(offExpandBuf, DAlignF_ * sizeof(uint32_t));
        pipe.InitBuffer(offRotBuf, DAlignF_ * sizeof(uint32_t));
        pipe.InitBuffer(signFullBuf, DAlignF_ * sizeof(float));

        if (mode_ == 1) {
            BuildInterleavedTables();
        }
    }

    __aicore__ inline void Process() {
        if (rowCount_ == 0) {
            return;
        }
        // Process q rows then k rows (same row range; cos/sin reloaded per row by s index).
        ProcessTensor(qGm, qOutGm);
        ProcessTensor(kGm, kOutGm);
    }

private:
    __aicore__ inline void ProcessTensor(GlobalTensor<T>& xGm, GlobalTensor<T>& yGm) {
        for (uint32_t r = 0; r < rowCount_; r++) {
            ComputeRow(r, xGm, yGm);
        }
    }

    __aicore__ inline uint32_t RowToSeqIdx(uint32_t r) {
        // r is the per-core local row index; absolute row = startRow_ + r.
        uint32_t absRow = startRow_ + r;
        if (layout_ == 0) {
            // (B,S,N,D): absRow = b*(S*N) + s*N + n  -> s = (absRow / N) % S
            return (absRow / numHeads_) % seqLen_;
        } else {
            // (B,N,S,D): absRow = b*(N*S) + n*S + s  -> s = absRow % S
            return absRow % seqLen_;
        }
    }

    __aicore__ inline void ComputeRow(uint32_t r, GlobalTensor<T>& xGm, GlobalTensor<T>& yGm) {
        uint32_t s = RowToSeqIdx(r);

        // --- CopyIn x ---
        LocalTensor<T> xUb = inQueueX.AllocTensor<T>();
        DataCopyExtParams copyX{1, static_cast<uint32_t>(D_ * sizeof(T)), 0, 0, 0};
        DataCopyPadExtParams<T> padX{false, 0, 0, 0};
        DataCopyPad(xUb, xGm[(uint64_t)r * D_], copyX, padX);
        inQueueX.EnQue(xUb);
        LocalTensor<T> xUbDeq = inQueueX.DeQue<T>();

        // --- CopyIn cos / sin (half-D rows) ---
        LocalTensor<T> cosUb = inQueueCos.AllocTensor<T>();
        DataCopyExtParams copyC{1, static_cast<uint32_t>(halfD_ * sizeof(T)), 0, 0, 0};
        DataCopyPadExtParams<T> padC{false, 0, 0, 0};
        DataCopyPad(cosUb, cosGm[(uint64_t)s * halfD_], copyC, padC);
        inQueueCos.EnQue(cosUb);
        LocalTensor<T> cosUbDeq = inQueueCos.DeQue<T>();

        LocalTensor<T> sinUb = inQueueSin.AllocTensor<T>();
        DataCopyPad(sinUb, sinGm[(uint64_t)s * halfD_], copyC, padC);
        inQueueSin.EnQue(sinUb);
        LocalTensor<T> sinUbDeq = inQueueSin.DeQue<T>();

        // --- Cast x -> fp32 (fp32 input: DataCopy; fp16/bf16: Cast CAST_NONE) ---
        LocalTensor<float> xFp32 = xFp32Buf.Get<float>();
        if constexpr (std::is_same_v<T, float>) {
            DataCopy(xFp32, xUbDeq, DAlignF_);
        } else {
            Cast(xFp32, xUbDeq, RoundMode::CAST_NONE, D_);
        }
        PipeBarrier<PIPE_V>();

        // --- Cast cos/sin -> fp32 ---
        LocalTensor<float> cosHalfF = cosHalfFBuf.Get<float>();
        LocalTensor<float> sinHalfF = sinHalfFBuf.Get<float>();
        if constexpr (std::is_same_v<T, float>) {
            DataCopy(cosHalfF, cosUbDeq, halfDAlignF_);
            DataCopy(sinHalfF, sinUbDeq, halfDAlignF_);
        } else {
            Cast(cosHalfF, cosUbDeq, RoundMode::CAST_NONE, halfD_);
            Cast(sinHalfF, sinUbDeq, RoundMode::CAST_NONE, halfD_);
        }
        PipeBarrier<PIPE_V>();

        LocalTensor<float> cosFullF = cosFullFBuf.Get<float>();
        LocalTensor<float> sinFullF = sinFullFBuf.Get<float>();
        LocalTensor<float> rotF = rotFBuf.Get<float>();

        if (mode_ == 0) {
            // half: cos_full = [cos_half | cos_half] (repeat-2x)
            DataCopy(cosFullF, cosHalfF, halfD_);
            DataCopy(cosFullF[halfD_], cosHalfF, halfD_);
            DataCopy(sinFullF, sinHalfF, halfD_);
            DataCopy(sinFullF[halfD_], sinHalfF, halfD_);
            PipeBarrier<PIPE_V>();
            // rotate_half = concat(-x2, x1): rot[0..h) <- x[h..D) then negate; rot[h..D) <- x[0..h)
            DataCopy(rotF, xFp32[halfD_], halfD_);
            DataCopy(rotF[halfD_], xFp32, halfD_);
            PipeBarrier<PIPE_V>();
            Muls(rotF, rotF, -1.0f, halfD_);   // negate first half -> [-x2 | x1]
            PipeBarrier<PIPE_V>();
        } else {
            // interleaved: cos_full[2k]=cos_full[2k+1]=cos_half[k] via Gather(offExpand[i]=i/2 bytes)
            Gather(cosFullF, cosHalfF, offExpandBuf.Get<uint32_t>(),
                   (uint32_t)0, D_);
            Gather(sinFullF, sinHalfF, offExpandBuf.Get<uint32_t>(),
                   (uint32_t)0, D_);
            PipeBarrier<PIPE_V>();
            // rotate_half interleaved: rot[i]=x[i^1], then *signFull[-1,1,-1,1..]
            Gather(rotF, xFp32, offRotBuf.Get<uint32_t>(),
                   (uint32_t)0, D_);
            PipeBarrier<PIPE_V>();
            Mul(rotF, rotF, signFullBuf.Get<float>(), D_);
            PipeBarrier<PIPE_V>();
        }

        // --- y = x*cos + rot*sin ---
        LocalTensor<float> mulF = mulFBuf.Get<float>();
        LocalTensor<float> yFp32 = yFp32Buf.Get<float>();
        Mul(mulF, xFp32, cosFullF, D_);
        PipeBarrier<PIPE_V>();
        Mul(yFp32, rotF, sinFullF, D_);
        PipeBarrier<PIPE_V>();
        Add(yFp32, yFp32, mulF, D_);
        PipeBarrier<PIPE_V>();

        // --- Cast y -> input dtype (fp32: DataCopy; fp16/bf16: Cast CAST_RINT = round-to-nearest-even) ---
        LocalTensor<T> yUb = outQueueY.AllocTensor<T>();
        if constexpr (std::is_same_v<T, float>) {
            DataCopy(yUb, yFp32, DAlignF_);
        } else {
            Cast(yUb, yFp32, RoundMode::CAST_RINT, D_);
        }
        outQueueY.EnQue<T>(yUb);
        LocalTensor<T> yUbDeq = outQueueY.DeQue<T>();

        DataCopyExtParams copyY{1, static_cast<uint32_t>(D_ * sizeof(T)), 0, 0, 0};
        DataCopyPad(yGm[(uint64_t)r * D_], yUbDeq, copyY);

        inQueueX.FreeTensor(xUbDeq);
        inQueueCos.FreeTensor(cosUbDeq);
        inQueueSin.FreeTensor(sinUbDeq);
        outQueueY.FreeTensor(yUbDeq);
    }

    __aicore__ inline void BuildInterleavedTables() {
        LocalTensor<uint32_t> offExpand = offExpandBuf.Get<uint32_t>();
        LocalTensor<uint32_t> offRot = offRotBuf.Get<uint32_t>();
        LocalTensor<float> signFull = signFullBuf.Get<float>();
        for (uint32_t i = 0; i < D_; i++) {
            offExpand.SetValue(i, (i / 2) * sizeof(float));           // byte offset within src
            offRot.SetValue(i, (i ^ 1) * sizeof(float));              // byte offset within src
            signFull.SetValue(i, ((i & 1U) == 0) ? -1.0f : 1.0f);
        }
        PipeBarrier<PIPE_V>();
    }

private:
    TPipe pipe;
    TQue<TPosition::VECIN, 1> inQueueX;
    TQue<TPosition::VECIN, 1> inQueueCos;
    TQue<TPosition::VECIN, 1> inQueueSin;
    TQue<TPosition::VECOUT, 1> outQueueY;
    TBuf<TPosition::VECCALC> xFp32Buf;
    TBuf<TPosition::VECCALC> cosHalfFBuf;
    TBuf<TPosition::VECCALC> sinHalfFBuf;
    TBuf<TPosition::VECCALC> cosFullFBuf;
    TBuf<TPosition::VECCALC> sinFullFBuf;
    TBuf<TPosition::VECCALC> rotFBuf;
    TBuf<TPosition::VECCALC> mulFBuf;
    TBuf<TPosition::VECCALC> yFp32Buf;
    TBuf<TPosition::VECCALC> offExpandBuf;
    TBuf<TPosition::VECCALC> offRotBuf;
    TBuf<TPosition::VECCALC> signFullBuf;
    GlobalTensor<T> qGm;
    GlobalTensor<T> kGm;
    GlobalTensor<T> cosGm;
    GlobalTensor<T> sinGm;
    GlobalTensor<T> qOutGm;
    GlobalTensor<T> kOutGm;
    uint32_t D_;
    uint32_t halfD_;
    uint32_t DAlignT_;
    uint32_t DAlignF_;
    uint32_t halfDAlignT_;
    uint32_t halfDAlignF_;
    uint32_t rowCount_;
    uint32_t startRow_;
    uint32_t layout_;
    uint32_t mode_;
    uint32_t seqLen_;
    uint32_t numHeads_;
};
```

### after

- path: `operators/apply_rotary_pos_emb/apply_rotary_pos_emb.asc`
- symbol: `KernelApplyRotaryPosEmb<T>`
- claim: cachedS_ 控制系数重载，同一行的 q/k 共用 resident cosFullF/sinFullF

```cpp
template <typename T>
class KernelApplyRotaryPosEmb {
public:
    __aicore__ inline KernelApplyRotaryPosEmb() {}

    __aicore__ inline void Init(GM_ADDR query, GM_ADDR key, GM_ADDR cos, GM_ADDR sin,
                               GM_ADDR queryOut, GM_ADDR keyOut,
                               uint32_t totalRows, uint32_t headDim,
                               uint32_t rowsPerBlock, uint32_t layout, uint32_t rotaryMode,
                               uint32_t seqLen, uint32_t numHeads) {
        D_ = headDim;
        halfD_ = headDim / 2;
        layout_ = layout;
        mode_ = rotaryMode;          // 0 = half, 1 = interleaved
        seqLen_ = seqLen;
        numHeads_ = numHeads;

        uint32_t blockIdx = GetBlockIdx();
        uint32_t startRow = blockIdx * rowsPerBlock;
        if (startRow >= totalRows) {
            rowCount_ = 0;
            startRow_ = 0;
        } else {
            startRow_ = startRow;
            uint32_t remaining = totalRows - startRow;
            rowCount_ = (rowsPerBlock < remaining) ? rowsPerBlock : remaining;
        }

        // 32B-aligned allocation counts (padding tail never read).
        constexpr uint32_t alignT = 32 / sizeof(T);      // 16 fp16/bf16, 8 fp32
        constexpr uint32_t alignF = 32 / sizeof(float);   // 8
        DAlignT_ = (headDim + alignT - 1) / alignT * alignT;
        DAlignF_ = (headDim + alignF - 1) / alignF * alignF;
        halfDAlignT_ = (halfD_ + alignT - 1) / alignT * alignT;
        halfDAlignF_ = (halfD_ + alignF - 1) / alignF * alignF;

        // GM buffers (per-core row range for q/k; full cos/sin).
        qGm.SetGlobalBuffer((__gm__ T*)query + (uint64_t)startRow_ * headDim,
                            (uint64_t)rowCount_ * headDim);
        kGm.SetGlobalBuffer((__gm__ T*)key + (uint64_t)startRow_ * headDim,
                            (uint64_t)rowCount_ * headDim);
        qOutGm.SetGlobalBuffer((__gm__ T*)queryOut + (uint64_t)startRow_ * headDim,
                               (uint64_t)rowCount_ * headDim);
        kOutGm.SetGlobalBuffer((__gm__ T*)keyOut + (uint64_t)startRow_ * headDim,
                               (uint64_t)rowCount_ * headDim);
        cosGm.SetGlobalBuffer((__gm__ T*)cos, (uint64_t)seqLen * halfD_);
        sinGm.SetGlobalBuffer((__gm__ T*)sin, (uint64_t)seqLen * halfD_);

        // UB buffers (per-row compute; all initialized always to avoid conditional-Init hazard).
        pipe.InitBuffer(inQueueX, 1, DAlignT_ * sizeof(T));
        pipe.InitBuffer(inQueueCos, 1, halfDAlignT_ * sizeof(T));
        pipe.InitBuffer(inQueueSin, 1, halfDAlignT_ * sizeof(T));
        pipe.InitBuffer(outQueueY, 1, DAlignT_ * sizeof(T));
        pipe.InitBuffer(xFp32Buf, DAlignF_ * sizeof(float));
        pipe.InitBuffer(cosHalfFBuf, halfDAlignF_ * sizeof(float));
        pipe.InitBuffer(sinHalfFBuf, halfDAlignF_ * sizeof(float));
        pipe.InitBuffer(cosFullFBuf, DAlignF_ * sizeof(float));
        pipe.InitBuffer(sinFullFBuf, DAlignF_ * sizeof(float));
        pipe.InitBuffer(rotFBuf, DAlignF_ * sizeof(float));
        pipe.InitBuffer(mulFBuf, DAlignF_ * sizeof(float));
        pipe.InitBuffer(yFp32Buf, DAlignF_ * sizeof(float));
        // interleaved offset/sign tables (built once; used only in interleaved mode).
        pipe.InitBuffer(offExpandBuf, DAlignF_ * sizeof(uint32_t));
        pipe.InitBuffer(offRotBuf, DAlignF_ * sizeof(uint32_t));
        pipe.InitBuffer(signFullBuf, DAlignF_ * sizeof(float));

        if (mode_ == 1) {
            BuildInterleavedTables();
        }
        cachedS_ = ~0u;  // invalid -> first row always reloads cos/sin
    }

    __aicore__ inline void Process() {
        if (rowCount_ == 0) {
            return;
        }
        // AFTER (P1): single row loop; cos/sin cached per-s (reload only on s-change) and shared
        // between q and k. Layout=0: s stable across N heads -> N x fewer cos/sin GM DMA;
        // layout=1: s changes every row but q/k share -> halve. Math identical to BEFORE.
        for (uint32_t r = 0; r < rowCount_; r++) {
            uint32_t s = RowToSeqIdx(r);
            EnsureCosSinLoaded(s);
            ComputeOne(r, qGm, qOutGm);
            ComputeOne(r, kGm, kOutGm);
        }
    }

private:
    __aicore__ inline uint32_t RowToSeqIdx(uint32_t r) {
        // r is the per-core local row index; absolute row = startRow_ + r.
        uint32_t absRow = startRow_ + r;
        if (layout_ == 0) {
            // (B,S,N,D): absRow = b*(S*N) + s*N + n  -> s = (absRow / N) % S
            return (absRow / numHeads_) % seqLen_;
        } else {
            // (B,N,S,D): absRow = b*(N*S) + n*S + s  -> s = absRow % S
            return absRow % seqLen_;
        }
    }

    // Load+expand cos/sin for sequence index s into resident cosFullF/sinFullF; reload only on s change.
    // First MTE2->V sync via TQue DeQue (avoids D26b bare-TBuf hazard); resident TBufs are V-pipe only.
    __aicore__ inline void EnsureCosSinLoaded(uint32_t s) {
        if (s == cachedS_) {
            return;
        }
        DataCopyExtParams copyC{1, static_cast<uint32_t>(halfD_ * sizeof(T)), 0, 0, 0};
        DataCopyPadExtParams<T> padC{false, 0, 0, 0};

        LocalTensor<T> cosUb = inQueueCos.AllocTensor<T>();
        DataCopyPad(cosUb, cosGm[(uint64_t)s * halfD_], copyC, padC);
        inQueueCos.EnQue(cosUb);
        LocalTensor<T> cosUbDeq = inQueueCos.DeQue<T>();

        LocalTensor<T> sinUb = inQueueSin.AllocTensor<T>();
        DataCopyPad(sinUb, sinGm[(uint64_t)s * halfD_], copyC, padC);
        inQueueSin.EnQue(sinUb);
        LocalTensor<T> sinUbDeq = inQueueSin.DeQue<T>();

        LocalTensor<float> cosHalfF = cosHalfFBuf.Get<float>();
        LocalTensor<float> sinHalfF = sinHalfFBuf.Get<float>();
        if constexpr (std::is_same_v<T, float>) {
            DataCopy(cosHalfF, cosUbDeq, halfDAlignF_);
            DataCopy(sinHalfF, sinUbDeq, halfDAlignF_);
        } else {
            Cast(cosHalfF, cosUbDeq, RoundMode::CAST_NONE, halfD_);
            Cast(sinHalfF, sinUbDeq, RoundMode::CAST_NONE, halfD_);
        }
        PipeBarrier<PIPE_V>();

        LocalTensor<float> cosFullF = cosFullFBuf.Get<float>();
        LocalTensor<float> sinFullF = sinFullFBuf.Get<float>();
        if (mode_ == 0) {
            // half: cos_full = [cos_half | cos_half] (repeat-2x)
            DataCopy(cosFullF, cosHalfF, halfD_);
            DataCopy(cosFullF[halfD_], cosHalfF, halfD_);
            DataCopy(sinFullF, sinHalfF, halfD_);
            DataCopy(sinFullF[halfD_], sinHalfF, halfD_);
        } else {
            // interleaved: cos_full[2k]=cos_full[2k+1]=cos_half[k] via Gather(offExpand byte offsets)
            Gather(cosFullF, cosHalfF, offExpandBuf.Get<uint32_t>(), (uint32_t)0, D_);
            Gather(sinFullF, sinHalfF, offExpandBuf.Get<uint32_t>(), (uint32_t)0, D_);
        }
        PipeBarrier<PIPE_V>();

        inQueueCos.FreeTensor(cosUbDeq);
        inQueueSin.FreeTensor(sinUbDeq);
        cachedS_ = s;
    }

    // Compute y = x*cos_full + rotate_half(x)*sin_full for one row, using cached cosFullF/sinFullF.
    __aicore__ inline void ComputeOne(uint32_t r, GlobalTensor<T>& xGm, GlobalTensor<T>& yGm) {
        // --- CopyIn x ---
        LocalTensor<T> xUb = inQueueX.AllocTensor<T>();
        DataCopyExtParams copyX{1, static_cast<uint32_t>(D_ * sizeof(T)), 0, 0, 0};
        DataCopyPadExtParams<T> padX{false, 0, 0, 0};
        DataCopyPad(xUb, xGm[(uint64_t)r * D_], copyX, padX);
        inQueueX.EnQue(xUb);
        LocalTensor<T> xUbDeq = inQueueX.DeQue<T>();

        // --- Cast x -> fp32 (fp32: DataCopy; fp16/bf16: Cast CAST_NONE) ---
        LocalTensor<float> xFp32 = xFp32Buf.Get<float>();
        if constexpr (std::is_same_v<T, float>) {
            DataCopy(xFp32, xUbDeq, DAlignF_);
        } else {
            Cast(xFp32, xUbDeq, RoundMode::CAST_NONE, D_);
        }
        PipeBarrier<PIPE_V>();

        LocalTensor<float> cosFullF = cosFullFBuf.Get<float>();
        LocalTensor<float> sinFullF = sinFullFBuf.Get<float>();
        LocalTensor<float> rotF = rotFBuf.Get<float>();

        if (mode_ == 0) {
            // rotate_half = concat(-x2, x1): rot[0..h) <- x[h..D) then negate; rot[h..D) <- x[0..h)
            DataCopy(rotF, xFp32[halfD_], halfD_);
            DataCopy(rotF[halfD_], xFp32, halfD_);
            PipeBarrier<PIPE_V>();
            Muls(rotF, rotF, -1.0f, halfD_);   // negate first half -> [-x2 | x1]
            PipeBarrier<PIPE_V>();
        } else {
            // rotate_half interleaved: rot[i]=x[i^1], then *signFull[-1,1,-1,1..]
            Gather(rotF, xFp32, offRotBuf.Get<uint32_t>(), (uint32_t)0, D_);
            PipeBarrier<PIPE_V>();
            Mul(rotF, rotF, signFullBuf.Get<float>(), D_);
            PipeBarrier<PIPE_V>();
        }

        // --- y = x*cos + rot*sin ---
        LocalTensor<float> mulF = mulFBuf.Get<float>();
        LocalTensor<float> yFp32 = yFp32Buf.Get<float>();
        Mul(mulF, xFp32, cosFullF, D_);
        PipeBarrier<PIPE_V>();
        Mul(yFp32, rotF, sinFullF, D_);
        PipeBarrier<PIPE_V>();
        Add(yFp32, yFp32, mulF, D_);
        PipeBarrier<PIPE_V>();

        // --- Cast y -> input dtype (fp32: DataCopy; fp16/bf16: Cast CAST_RINT = round-to-nearest-even) ---
        LocalTensor<T> yUb = outQueueY.AllocTensor<T>();
        if constexpr (std::is_same_v<T, float>) {
            DataCopy(yUb, yFp32, DAlignF_);
        } else {
            Cast(yUb, yFp32, RoundMode::CAST_RINT, D_);
        }
        outQueueY.EnQue<T>(yUb);
        LocalTensor<T> yUbDeq = outQueueY.DeQue<T>();

        DataCopyExtParams copyY{1, static_cast<uint32_t>(D_ * sizeof(T)), 0, 0, 0};
        DataCopyPad(yGm[(uint64_t)r * D_], yUbDeq, copyY);

        inQueueX.FreeTensor(xUbDeq);
        outQueueY.FreeTensor(yUbDeq);
    }

    __aicore__ inline void BuildInterleavedTables() {
        LocalTensor<uint32_t> offExpand = offExpandBuf.Get<uint32_t>();
        LocalTensor<uint32_t> offRot = offRotBuf.Get<uint32_t>();
        LocalTensor<float> signFull = signFullBuf.Get<float>();
        for (uint32_t i = 0; i < D_; i++) {
            offExpand.SetValue(i, (i / 2) * sizeof(float));           // byte offset within src
            offRot.SetValue(i, (i ^ 1) * sizeof(float));              // byte offset within src
            signFull.SetValue(i, ((i & 1U) == 0) ? -1.0f : 1.0f);
        }
        PipeBarrier<PIPE_V>();
    }

private:
    TPipe pipe;
    TQue<TPosition::VECIN, 1> inQueueX;
    TQue<TPosition::VECIN, 1> inQueueCos;
    TQue<TPosition::VECIN, 1> inQueueSin;
    TQue<TPosition::VECOUT, 1> outQueueY;
    TBuf<TPosition::VECCALC> xFp32Buf;
    TBuf<TPosition::VECCALC> cosHalfFBuf;
    TBuf<TPosition::VECCALC> sinHalfFBuf;
    TBuf<TPosition::VECCALC> cosFullFBuf;
    TBuf<TPosition::VECCALC> sinFullFBuf;
    TBuf<TPosition::VECCALC> rotFBuf;
    TBuf<TPosition::VECCALC> mulFBuf;
    TBuf<TPosition::VECCALC> yFp32Buf;
    TBuf<TPosition::VECCALC> offExpandBuf;
    TBuf<TPosition::VECCALC> offRotBuf;
    TBuf<TPosition::VECCALC> signFullBuf;
    GlobalTensor<T> qGm;
    GlobalTensor<T> kGm;
    GlobalTensor<T> cosGm;
    GlobalTensor<T> sinGm;
    GlobalTensor<T> qOutGm;
    GlobalTensor<T> kOutGm;
    uint32_t D_;
    uint32_t halfD_;
    uint32_t DAlignT_;
    uint32_t DAlignF_;
    uint32_t halfDAlignT_;
    uint32_t halfDAlignF_;
    uint32_t rowCount_;
    uint32_t startRow_;
    uint32_t layout_;
    uint32_t mode_;
    uint32_t seqLen_;
    uint32_t numHeads_;
    uint32_t cachedS_;   // AFTER (P1): cached sequence index for cos/sin resident reuse
};
```

正式 AFTER 与成对比较命令（trace 中原样执行）：

### 310P/CANN 9.0.0 补充：核内按 position 复用 Taylor sin/cos

原 `Process`（每行一次 `DoRow`，行内重算 sin/cos）：

```cpp
    __aicore__ inline void Process()
    {
        const int64_t step = GetBlockNum();
        for (int64_t row = GetBlockIdx(); row < rows_; row += step) {
            DoRow(row);
        }
    }
```

新 `Process`：

```cpp
    __aicore__ inline void Process()
    {
        // [2026-12-01] 同一 position 的 sin/cos 只算一次，再施转所有 r ≡ s (mod sq) 的行：
        // 原实现每个 (b,head) 行都重算一遍 Taylor sin/cos（b·n 冗余，case20 为 16×），
        // 是本 kernel 的主成本。行序为 (b,n,s) ⇒ position = row % sq；每行的 apply
        // op 序列不变 ⇒ 数值逐位相同。
        const int64_t step = GetBlockNum();
        for (int64_t s = GetBlockIdx(); s < sq_; s += step) {
            ComputeSinCos(s);
            for (int64_t row = s; row < rows_; row += sq_) {
                DoApply(row);
            }
        }
    }
```

`ComputeSinCos` 与 `DoApply`：

```cpp
    __aicore__ inline void ComputeSinCos(int64_t i)
    {
        Muls(angU_, frqU_, static_cast<float>(i), d2_);
        PipeBarrier<PIPE_ALL>();
        SinCos(d2_);
    }

    __aicore__ inline void DoApply(int64_t row)
    {
        DataCopyParams dp;
        dp.blockCount = 1;
        dp.blockLen = static_cast<uint16_t>(d2_ * sizeof(float) / 32);
        dp.srcStride = 0;
        dp.dstStride = 0;
        DataCopy(xeU_, xeGM_[row * d2_], dp);
        DataCopy(xoU_, xoGM_[row * d2_], dp);
        Mte2ToV();
        Mul(tmpU_, xeU_, cosU_, d2_);                    // xe*cos
        Mul(tmp2U_, xoU_, sinU_, d2_);                   // xo*sin
        Sub(tmpU_, tmpU_, tmp2U_, d2_);                  // out_e
        PipeBarrier<PIPE_ALL>();
        Cast(yhU_, tmpU_, RoundMode::CAST_NONE, d2_);
        VToMte3();
        DataCopyParams dph;
        dph.blockCount = 1;
        dph.blockLen = static_cast<uint16_t>(d2_ * sizeof(half) / 32);
        dph.srcStride = 0;
        dph.dstStride = 0;
        DataCopy(yeGM_[row * d2_], yhU_, dph);
        PipeBarrier<PIPE_ALL>();
        Mul(tmpU_, xoU_, cosU_, d2_);                    // xo*cos
        Mul(tmp2U_, xeU_, sinU_, d2_);                   // xe*sin
        Add(tmpU_, tmpU_, tmp2U_, d2_);                  // out_o
        PipeBarrier<PIPE_ALL>();
        Cast(yhU_, tmpU_, RoundMode::CAST_NONE, d2_);
        VToMte3();
        DataCopy(yoGM_[row * d2_], yhU_, dph);
        PipeBarrier<PIPE_ALL>();
    }
```

`ComputeSinCos(s)` 对同一 s 的输入与原来每行内的 `Muls(angU_, frqU_, i) + SinCos(d2_)` 完全相同，Taylor 级数是确定性的，因此每个 position 的 sin/cos 位模式不变；`DoApply` 保留了原 `DoRow` 的全部逐行 op 序列与屏障，所以整体输出逐位不变。

### 310P/CANN 9.0.0 补充二：per-shape 的 RoPE/ALiBi 表缓存（OptimizedFlashAttention）

这与上一节「核内按 position 复用」是**两个不同机制**：上一节消除的是同一 kernel 内同一 position 系数的重复计算/搬运；本节消除的是 golden 每次 forward 都重新构造只依赖形状的 RoPE/ALiBi 表。

OptimizedFlashAttention 的 golden 在每次 forward 内部构造 RoPE 与 ALiBi：

```python
def _apply_rope(self, x, position_ids, d_k):
    inv_freq = 1.0 / (10000.0 ** (torch.arange(0, d_k, 2, device=x.device).float() / d_k))
    sincos = torch.einsum('bi,j->bij', position_ids.float(), inv_freq)
    sin = sincos.sin().repeat_interleave(2, dim=-1)
    cos = sincos.cos().repeat_interleave(2, dim=-1)
    x_rot = torch.stack([-x[..., 1::2], x[..., ::2]], dim=-1).flatten(-2)
    return x * cos.unsqueeze(1) + x_rot * sin.unsqueeze(1)

def _compute_alibi_bias(self, seq_len_q, seq_len_k, n_heads, device):
    slopes = 2 ** (-8 * torch.arange(n_heads, device=device) / n_heads)
    q_pos = torch.arange(seq_len_q, device=device).unsqueeze(1)
    k_pos = torch.arange(seq_len_k, device=device).unsqueeze(0)
    relative_pos = -(q_pos - k_pos).abs()
    return slopes.unsqueeze(-1).unsqueeze(-1) * relative_pos.unsqueeze(0)
```

这些表只依赖形状（`b, sq, skv, d_k, n_heads`）与 device，不依赖输入数值；golden 却在每个 case 的每次调用里重算。本轨迹 50 个 case 中 25 个 use_rope、25 个 use_alibi（12 个两者都有）。大 S 时 ALiBi bias 是 `[n, sq, skv]`，可达 GB 级（本轨迹最大约 2.1GB fp32），每次 forward 重算要多个 kernel、数十 GB 的读写。

候选实现把表移到 Python 侧，按 key 缓存一次（verbatim）：

```python
class ModelNew(nn.Module):
    def __init__(self):
        super().__init__()
        self._rope_cache = {}
        self._alibi_cache = {}
        import ofa_kernel  # noqa: F401  registers torch.ops.npu
        self._op = torch.ops.npu.optimized_flash_attention

    def _rope_tables(self, b, sq, d_k, device):
        key = (b, sq, d_k, device)
        tab = self._rope_cache.get(key)
        if tab is None:
            inv_freq = 1.0 / (10000.0 ** (torch.arange(0, d_k, 2, device=device).float() / d_k))
            position_ids = torch.arange(sq, device=device).unsqueeze(0).expand(b, -1)
            sincos = torch.einsum('bi,j->bij', position_ids.float(), inv_freq)
            sin = sincos.sin().repeat_interleave(2, dim=-1)
            cos = sincos.cos().repeat_interleave(2, dim=-1)
            sign = torch.ones(d_k, device=device)
            sign[0::2] = -1.0
            tab = (cos.contiguous(), (sin * sign).contiguous())
            self._rope_cache.clear()
            self._rope_cache[key] = tab
        return tab

    def _alibi(self, sq, skv, n, device):
        key = (sq, skv, n, device)
        bias = self._alibi_cache.get(key)
        if bias is None:
            slopes = 2 ** (-8 * torch.arange(n, device=device) / n)
            q_pos = torch.arange(sq, device=device).unsqueeze(1)
            k_pos = torch.arange(skv, device=device).unsqueeze(0)
            relative_pos = -(q_pos - k_pos).abs()
            bias = (slopes.unsqueeze(-1).unsqueeze(-1) * relative_pos.unsqueeze(0)).contiguous()
            self._alibi_cache.clear()
            self._alibi_cache[key] = bias
        return bias

    def forward(self, query, key, value, use_rope=True, use_alibi=False,
                scale=None, pse=None, sink=None):
        b, n, sq, d_k = query.shape
        skv = key.shape[2]
        ...
        cos2 = sin2 = None
        if use_rope:
            cos2, sin2 = self._rope_tables(b, sq, d_k, query.device)
        alibi = self._alibi(sq, skv, n, query.device) if use_alibi else None
        return self._op(query.contiguous(), key.contiguous(), value.contiguous(),
                        cos2, sin2, alibi, pse, sink,
                        scale_val, 1 if fold else 0,
                        1 if use_rope else 0, 1 if use_alibi else 0)
```

host 侧可选输入（verbatim，节选）：

```cpp
at::Tensor optimized_flash_attention(
    const at::Tensor &query, const at::Tensor &key, const at::Tensor &value,
    const c10::optional<at::Tensor> &cos2,
    const c10::optional<at::Tensor> &sin_signed,
    const c10::optional<at::Tensor> &alibi,
    const c10::optional<at::Tensor> &pse,
    const c10::optional<at::Tensor> &sink,
    double scale, int64_t fold_scale, int64_t use_rope, int64_t use_alibi)
{
    ...
    if (use_alibi != 0) {
        TORCH_CHECK(alibi.has_value(), "alibi bias missing");
        scores = scores + (*alibi).unsqueeze(0);
    }
}
```

缓存契约（必须与 per-position 复用分开记）：

- key 必须包含所有影响值的维度：RoPE 用 `(b, sq, d_k, device)`，ALiBi 用 `(sq, skv, n, device)`；遗漏 device/b/d_k 会拿到错误表（数值错误但未必报错）。
- 每次新 key 时 `clear()` 只保留最近一份，避免 GB 级表累积；大 S 的 ALiBi 表可达约 2.1GB。
- 缓存假设 position_ids 固定为 arange；若模型支持自定义 position_ids，必须把 position_ids 纳入 key 或禁用缓存。
- 缓存放在 Python 侧（`ModelNew`），host op 的 alibi/cos2/sin_signed 是可选输入（`c10::optional<at::Tensor>`），不传时按原路径处理。
- 没有把 RoPE 的 `repeat_interleave` 折进 kernel：本轨迹选择最小改动，先消除重复构造。

## 设计决策

- 选用“按 s 缓存 + q/k 共享”作为一个可回滚的系数搬运削减候选：layout=0 可跨连续 head 复用，layout=1 即使 s 每行变化，仍能在 q/k 间复用一次。
- 首次 MTE2→V 同步仍通过 `TQue` 的 EnQue/DeQue 建立；常驻的 `TBuf` 只承载 V-pipe 后续读取，避免把同步假设藏在裸 TBuf 搬运中。
- 未同时加入双缓冲、多行 tile 或删除 PipeBarrier，避免多机制叠加导致 A/B 无法归因。
- 设计评审曾担心“缓存 + q/k 共享”不是最小改动；保留 q/k 共享是因为 layout=1 下单纯按 s 缓存没有跨行复用。当前方案属于 `recommended_fastpath`。
- 310P 补充：选择「kernel 内按 position 摊销」，而不是两阶段（先写 sin/cos 表到 GM，再起 apply 内核）：不增加 kernel launch、不增加 GM workspace，也不需要在 host 用 torch 预计算三角函数（host 数学会违反形式门「核心数学在自研 AscendC kernel 内」的约束）。
- 310P 补充：保留原 `DoApply` 的逐行屏障纪律（每个输出 DataCopy 后的 `PIPE_ALL`）；本会话已证实删除 rope 屏障会导致非确定错行（见 [同 V 管冗余 PipeBarrier 可去除](same_v_pipe_redundant_pipebarrier_removal.md) 的反例），所以这里只消除冗余计算，不动同步。
- 310P 补充：备选「按 R 行向量化 apply + 查表」被放弃：需要按行 gather sin/cos，复杂度高，且仍要解决同样的屏障约束。循环按 position 跨行（GM 行跨度为 sq_），但每行的 `DataCopy` 仍是 d2 个 float 的连续段，搬运粒度不变。

## 性能影响

- 同一 a3 平台、同一正式用例集与冻结测试下，AFTER 相对 BEFORE 的平均 speedup 比值提升 `27.7%`（来源平台：a3；证据等级：artifact_verified）。
- 20 项成对用例全部变快；按 layout 分组，layout=0 平均 elapsed 下降约 `22.0%`，layout=1 下降约 `33.3%`（参照路线：未缓存且 q/k 分离的 BEFORE；来源平台：a3；证据等级：artifact_verified）。
- 这是一次 BEFORE/AFTER 配对，没有重复采样、方差或置信区间；结果支持该机制，但不是统计因果证明，也不应外推为通用收益。
- 310P 补充：未完成性能测量——asc-only 探针（cases 0/15/20/30）在会话结束时未返回结果；本卡只验证「逐位不变」，不宣称加速比或相对代价。

- 310P per-shape 表缓存（来源平台：310p；参照路线：同一 benchmark 的冻结 golden 最快忠实 compose）：9-case 子集 geomean **7.46×**、median 8.80、min 1.20、max 26.30；无 rope/alibi 的 case 3 为 1.203×（纯结构收益下界），带 alibi 的大 S case 3.335×/8.073×。**7.46× 是“跳过死 QK + 表缓存 + scale 折 q”三项合计**，表缓存单项贡献未隔离；同一组合口径见 [OptimizedFlashAttention 跳过死 QK](ofa_dead_qk_before_rope_skip.md)，本卡不把 7.46× 归因于表缓存。（上一段「未完成性能测量」指 per-position 复用那条 310P 轨迹；本 bullet 的 7.46× 来自另一条 per-shape 表缓存轨迹，两者不矛盾。）
- 缓存本身需要显存：大 S 的 alibi 表可达约 2.1GB；实现用 `clear()` 只保留一份，避免多 case 累积。

## 系统信息

- 310P 补充：Ascend310P3（dav-m200），CANN 9.0.0，`SOC_VERSION=Ascend310P3`；文件 `op_kernel/ofa_attention.cpp`（`class OfaRope`）；构建 `cd build && source /usr/local/Ascend/cann-9.0.0/set_env.sh && make -j8`，再 `cp build/ofa_ext*.so ofa_kernel/_kernel.so`；校验 `tools/validate_compose.py --gate-dir 54_OptimizedFlashAttention/perf/gate_compose --cases ... --impl`（与冻结 golden 逐位一致的 compose 基线对比）。
- a3 实例的系统信息沿用原卡上下文（平台 a3，CANN 版本 unknown）。

- 310P per-shape 表缓存补充（另一条独立轨迹）：Ascend310P3（dav-m200），CANN 9.0.0，torch_npu 2.9.0.post2；文件 `310P/L4/54_OptimizedFlashAttention/model_new_ascendc.py`（`_rope_tables/_alibi`）、`op_host/optimized_flash_attention.cpp`（可选输入）、`perf/performance.json`；benchmark `54_OptimizedFlashAttention.py`（`_apply_rope`/`_compute_alibi_bias` 在 forward 内调用）。

## 预防

- 为逐行 kernel 画出只读系数的索引：若多个输入或连续行映射到同一索引，先找可驻留的 UB 表。
- 缓存状态必须用无效哨兵初始化，保证第一行必加载。
- 把 MTE2→V 的同步责任留在明确的队列协议中；不要因为 TBuf 可复用就删除首次同步。
- 性能改动前后冻结源码、构建和测试 blob，并做逐用例成对比较与正确性等价检查。
- 改 RoPE/位置编码类内核前，先确认行序与 position 的映射（`row % sq`）以及 skv==sq 前提。
- 复用类优化必须用同一组代表 case 做逐位校验；只校验 1 个 case 不足以覆盖 tail/alibi 的不同组合。

- 先判断哪些中间量是“形状的函数”（RoPE 表、ALiBi、causal mask、位置编码），能按 (shape, device) 缓存就缓存；per-shape 表缓存与 per-position 核内复用要分开评估。
- 缓存 key 必须覆盖 b/sq/skv/d_k/n/device；缓存大小要设上限（GB 级 bias 不能无限累积）。
- 缓存假设 position_ids 是 arange；支持自定义 position_ids 时必须纳入 key 或禁用缓存。

## 验证信号

以下信号均来自本次开发会话修复前后的实际构建、运行或评测输出。

- 修复前：冻结基线正确性为 20/20。（来源平台：a3；证据等级: tool_observed）。
- 修复后：AFTER 正确性仍为 20/20，同负载平均 speedup 相对冻结基线提升 27.7%，无正确性回退。（来源平台：a3；证据等级: tool_observed）。

310P/CANN 9.0.0 补充（另一条独立轨迹）：

- `validate_compose` 对 case 0/2/6/15/20：`golden-vs-compose` 与 `impl-vs-compose` 全部 `maxabs=0.000e+00`，输出 `ALL_BITEXACT`（来源平台：310p；证据等级：tool_observed）。
- 改造后的内核已重新编译并安装到 `ofa_kernel/_kernel.so`，上述校验使用该构建（来源平台：310p；证据等级：tool_observed）。

310P/CANN 9.0.0 per-shape 表缓存补充（另一条独立轨迹）：

- 冻结 golden 源码在 forward 内重算 RoPE/ALiBi（`_apply_rope`/`_compute_alibi_bias`），表只依赖形状与 device（来源平台：310p；证据等级：artifact_verified——frozen 源码逐字读取）。
- 全量 49/49 PASS（case45 golden OOM 排除）；cases 48/49 maxabs 1.13e-5/5.2e-5（来源平台：310p；证据等级：tool_observed）。
- 9-case 性能 geomean 7.46×（median 8.80，min 1.20，max 26.30；三项合计，表缓存单项未隔离；参照路线：同一 benchmark 的冻结 golden 最快忠实 compose）；无 rope/alibi case 1.203×（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- layout=1 下 s 每行变化，跨行缓存无收益，主要收益来自 q/k 共享；若只有单输入则这一部分也消失。
- 只验证了当前 UB 容量足以常驻一行展开系数的行宽；更大行宽必须重新计算 UB 占用。
- 当前结果仍低于参照路径，不能把该候选宣称为全局性能最优；多行 tile、双缓冲等方向未在本闭环验证。
- 其他平台未验证；推断可迁移前须重跑 profiler 与成对正式评测。
- 310P 补充：性能收益未验证（asc-only 探针未返回）；依赖 `position = row % sq`，只在 skv==sq 语义下成立；skv≠sq 未验证；只在 310P 验证，其他平台需重新确认 `SinCos` 实现。
- 310P 补充未决项（优先）：补测 12 例代表集 asc-only before/after 确认实际收益；host 侧加 `TORCH_CHECK(skv == sq)` 把既有假设变成 fail-loud（本会话只提出、未落地）。

- per-shape 表缓存只适用于 position_ids 固定（arange）、alibi slopes 固定的模型；动态 position_ids 或每请求不同 alibi 参数会使缓存失效。
- 大 S 的 `[n,sq,skv]` bias 可达 GB 级；显存紧张时要换用在线 bias 计算或分块，并保留 `clear()` 上限。
- RoPE 表依赖 `d_k` 与 `b`；key 漏掉 b/device/d_k 会静默拿到错误表。
- 其他平台/其他 attention 变体未验证；未决项（优先）：量化表缓存单项对 7.46× 组合的贡献，并验证 b 变化频繁时缓存的命中率与显存峰值。

## 坏实践

- 在 q 和 k 两个独立全量循环中无条件重复搬入相同 cos/sin。
- 同时引入缓存、双缓冲、多行 tile 与屏障删除，再只用一组 A/B 把全部收益归给其中一项。
- 310P 补充：不能把「按 position 复用」与「删除 rope 屏障」放在同一次构建里做：数值等价的是计算复用，屏障删除会引入竞态（见 [同 V 管冗余 PipeBarrier 可去除](same_v_pipe_redundant_pipebarrier_removal.md) 的反例）。
- 310P 补充：不要在 host 侧用 torch 预计算 sin/cos 表来省 kernel 计算——会把核心数学挪出 AscendC kernel，违反形式门。

- 每次 forward 重算形状相关的表；大 S 时既慢又产生 GB 级临时张量。
- 缓存 key 漏掉 device/b/d_k，跨 case 拿到错误表（数值错误但未必报错）。
- 无限累积缓存表造成显存泄漏；或假设 position_ids 永远是 arange 而不写进缓存契约。
- 把 per-shape 表缓存的 7.46× 与 per-position 核内复用混为一谈，或把三项组合收益归因到表缓存单项。

## 误诊

仅凭 kernel 占比高不能断言是算力瓶颈；本次结论还结合了源码中的逐行重复 DMA、Wait Time 和修改后的成对结果。

- 310P per-shape 轨迹最初以为 #54 的主要成本是 QK/PV matmul；读 golden 并测算后才发现 ALiBi bias 的构造（`[n,sq,skv]`）在大 S 下同样是 GB 级开销且完全可以缓存。
- 缓存后曾担心“缓存表会占满显存”，因此每次新 key 都 `clear()`；实际该子集只保留一份，未出现显存问题。
