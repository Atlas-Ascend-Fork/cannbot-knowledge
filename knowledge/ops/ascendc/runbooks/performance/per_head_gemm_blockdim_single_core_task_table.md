---
type: "Runbook"
title: BsaGemm 忽略 blockIdx 致单核 — 任务表分块
description: BlockSparseAttnBwd 的三类 GEMM 只做一次全 shape IterateAll 且 host blockDim 多为 1；改为 (M-tile×N-tile) 任务表后 12 例 geomean 1.150×、精度 50/50。
tags: [task.optimization, task.migration, topic.implementation.tiling, topic.programming_model.execution_unit.cube, topic.performance.optimization.optimization_overview]
status: stable
sources: []
created_at: '2026-12-07T02:18:50Z'
updated_at: '2026-12-07T02:18:50Z'
platforms: [310p]
---
# BsaGemm 忽略 blockIdx 致单核 — 任务表分块
## 现象

在 Ascend 310P 上给 BlockSparseAttnBwd（跨代迁移 2201→2002）跑性能门。先新建“最快忠实拼接”参考（与冻结 golden 逐位一致，仅去掉病态实现），12 例代表集上实测 geomean 0.785×（保守口径）/0.758×（parser-ref 变体），低于 1.0。用 msprof 的 op_summary 看 case6（exact_streaming，44 个头）：单次 forward 内 `bsa_gemm_at` 与 `bsa_gemm_nt` 合计约占 68% 的设备时间，`bsa_store3` 约 15%、`bsa_prep` 约 7%、`bsa_pds` 约 5%、`bsa_gemm_nn` 约 4%。读代码发现每个 `BsaGemm{NT,AT,NN}` 的 `Process()` 只做一次全 shape 的 `SetOrgShape`/`SetSingleShape`/`IterateAll`，完全没有读 `GetBlockIdx()`；host 的 `launch_*` 只按 `bd = bd_for((M + 127) / 128)` 给 blockDim。对 per-head GEMM，M 小于 128，`(M+127)/128 = 1`，即每个 GEMM 只用 1 个 cube 核；case6 有 44 个头，于是每 forward 有 88 次 `bsa_gemm_nt` + 88 次 `bsa_gemm_at` + 44 次 `bsa_gemm_nn` = 220 次单核 GEMM launch。

## 适用场景

- 工程形态：AscendC kernel 直调，跨代迁移性能优化
- API 路径：AscendC `MatmulImpl<GmA, GmBT/GmAT/GmB, GmC, MmBias>`、`SetOrgShape`/`SetSingleShape`/`SetTensorA`/`SetTensorB`/`IterateAll`、`GetBlockIdx/GetBlockNum`
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0
- 适用粒度：`same_operator`（只在 BlockSparseAttnBwd 验证；推断可迁移到其他“per-head/per-tile 单块 IterateAll”的 GEMM 内核，未验证）
- 路线优先级：`recommended_fastpath`
- 明确不适用 / 未验证：需要保持特定 K 分块/尾块语义的 507015 敏感形状；其他平台与算子未验证

## 根因

GEMM kernel 完全忽略 `blockIdx`，且 host 的 blockDim 只按 `ceil(M/128)` 取值；M 小于 128 时 `ceil(M/128)=1`，于是每个 per-(batch, head) GEMM 只用一个 cube 核。case6 的 44 个头 × 5 类 GEMM（S、dP、dV、dK、dQ）产生 220 次单核 launch，GEMM 时间（`bsa_gemm_at` 与 `bsa_gemm_nt` 合计）约占该 case 单次 forward 的 68%。

## 解决配方

### Before：三类 GEMM 各自只做一次全 shape IterateAll

`BsaGemmNT`（A [M,K] 非转置，B [N,K] 转置）：

```cpp
class BsaGemmNT {
public:
    __aicore__ inline void Init(GM_ADDR a, GM_ADDR b, GM_ADDR y, GM_ADDR tiling, int64_t M, int64_t N,
                                int64_t K, int64_t mt, TPipe *pipe)
    {
        aGM_.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(a));
        bGM_.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(b));
        yGM_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(y));
        M_ = M; N_ = N; K_ = K; mt_ = mt;
        pipe_ = pipe;
        pipe_->InitBuffer(bNd2Nz_, 8192);
        pipe_->InitBuffer(bTiling_, 256);
        pipe_->InitBuffer(bWs_, 32 * 1024);
        FetchTiling(bTiling_, tiling, &cubeTiling_);
        mm_.SetSubBlockIdx(0);
        mm_.Init(&cubeTiling_, pipe_);
        mm_.SetLocalWorkspace(bWs_.Get<uint8_t>());
    }
    __aicore__ inline void Process()
    {
        mm_.SetOrgShape(static_cast<int32_t>(M_), static_cast<int32_t>(N_), static_cast<int32_t>(K_));
        mm_.SetSingleShape(static_cast<int32_t>(M_), static_cast<int32_t>(N_), static_cast<int32_t>(K_));
        mm_.SetTensorA(aGM_[0], false);
        mm_.SetTensorB(bGM_[0], true);
        mm_.IterateAll(yGM_[0]);
        mm_.End();
    }
private:
    GlobalTensor<half> aGM_, bGM_;
    GlobalTensor<float> yGM_;
    TBuf<TPosition::VECCALC> bTiling_, bWs_, bNd2Nz_;
    TCubeTiling cubeTiling_;
    MatmulImpl<GmA, GmBT, GmC, MmBias> mm_;
    TPipe *pipe_{nullptr};
    int64_t M_{0}, N_{0}, K_{0}, mt_{128};
};
```

`BsaGemmAT`（A [K,M] 转置视图，B [K,N]）：

```cpp
class BsaGemmAT {
public:
    __aicore__ inline void Init(GM_ADDR a, GM_ADDR b, GM_ADDR y, GM_ADDR tiling, int64_t M, int64_t N,
                                int64_t K, int64_t mt, TPipe *pipe)
    {
        aGM_.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(a));
        bGM_.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(b));
        yGM_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(y));
        M_ = M; N_ = N; K_ = K; mt_ = mt;
        pipe_ = pipe;
        pipe_->InitBuffer(bNd2Nz_, 8192);
        pipe_->InitBuffer(bTiling_, 256);
        pipe_->InitBuffer(bWs_, 32 * 1024);
        FetchTiling(bTiling_, tiling, &cubeTiling_);
        mm_.SetSubBlockIdx(0);
        mm_.Init(&cubeTiling_, pipe_);
        mm_.SetLocalWorkspace(bWs_.Get<uint8_t>());
    }
    __aicore__ inline void Process()
    {
        mm_.SetOrgShape(static_cast<int32_t>(M_), static_cast<int32_t>(N_), static_cast<int32_t>(K_));
        mm_.SetSingleShape(static_cast<int32_t>(M_), static_cast<int32_t>(N_), static_cast<int32_t>(K_));
        mm_.SetTensorA(aGM_[0], true);
        mm_.SetTensorB(bGM_[0], false);
        mm_.IterateAll(yGM_[0]);
        mm_.End();
    }
```

`BsaGemmNN`（A [M,K]，B [K,N]）：

```cpp
class BsaGemmNN {
public:
    __aicore__ inline void Init(GM_ADDR a, GM_ADDR b, GM_ADDR y, GM_ADDR tiling, int64_t M, int64_t N,
                                int64_t K, int64_t mt, TPipe *pipe)
    {
        aGM_.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(a));
        bGM_.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(b));
        yGM_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(y));
        M_ = M; N_ = N; K_ = K; mt_ = mt;
        pipe_ = pipe;
        pipe_->InitBuffer(bNd2Nz_, 8192);
        pipe_->InitBuffer(bTiling_, 256);
        pipe_->InitBuffer(bWs_, 32 * 1024);
        FetchTiling(bTiling_, tiling, &cubeTiling_);
        mm_.SetSubBlockIdx(0);
        mm_.Init(&cubeTiling_, pipe_);
        mm_.SetLocalWorkspace(bWs_.Get<uint8_t>());
    }
    __aicore__ inline void Process()
    {
        mm_.SetOrgShape(static_cast<int32_t>(M_), static_cast<int32_t>(N_), static_cast<int32_t>(K_));
        mm_.SetSingleShape(static_cast<int32_t>(M_), static_cast<int32_t>(N_), static_cast<int32_t>(K_));
        mm_.SetTensorA(aGM_[0], false);
        mm_.SetTensorB(bGM_[0], false);
        mm_.IterateAll(yGM_[0]);
        mm_.End();
    }
```

Host 侧 launch lambda（blockDim 只按 M/128）：

```cpp
    auto launch_nt = [&](void *ap, void *bp, at::Tensor &y, int64_t M, int64_t N, int64_t K) {
        uint32_t bd = bd_for((M + 127) / 128);
        void *yp = y.data_ptr();
        void *tp = get_tiling(q, M, N, K, false, true).data_ptr();
        int64_t Mv = M, Nv = N, Kv = K, mtv = 128;
        EXEC_KERNEL_CMD(bsa_gemm_nt, bd, ap, bp, yp, tp, Mv, Nv, Kv, mtv);
    };
    auto launch_at = [&](void *ap, void *bp, at::Tensor &y, int64_t M, int64_t N, int64_t K) {
        uint32_t bd = bd_for((M + 127) / 128);
        void *yp = y.data_ptr();
        void *tp = get_tiling(q, M, N, K, true, false).data_ptr();
        int64_t Mv = M, Nv = N, Kv = K, mtv = 128;
        EXEC_KERNEL_CMD(bsa_gemm_at, bd, ap, bp, yp, tp, Mv, Nv, Kv, mtv);
    };
    auto launch_nn = [&](void *ap, void *bp, at::Tensor &y, int64_t M, int64_t N, int64_t K) {
        uint32_t bd = bd_for((M + 127) / 128);
        void *yp = y.data_ptr();
        void *tp = get_tiling(q, M, N, K, false, false).data_ptr();
        int64_t Mv = M, Nv = N, Kv = K, mtv = 128;
        EXEC_KERNEL_CMD(bsa_gemm_nn, bd, ap, bp, yp, tp, Mv, Nv, Kv, mtv);
    };
```

### After：按 (M-tile × N-tile) 任务表并行

`BsaGemmNT`：

```cpp
class BsaGemmNT {
public:
    __aicore__ inline void Init(GM_ADDR a, GM_ADDR b, GM_ADDR y, GM_ADDR tiling, int64_t M, int64_t N,
                                int64_t K, int64_t mt, int64_t nt, TPipe *pipe)
    {
        aGM_.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(a));
        bGM_.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(b));
        yGM_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(y));
        M_ = M; N_ = N; K_ = K; mt_ = mt; nt_ = nt;
        pipe_ = pipe;
        pipe_->InitBuffer(bNd2Nz_, 8192);
        pipe_->InitBuffer(bTiling_, 256);
        pipe_->InitBuffer(bWs_, 32 * 1024);
        FetchTiling(bTiling_, tiling, &cubeTiling_);
        mm_.SetSubBlockIdx(0);
        mm_.Init(&cubeTiling_, pipe_);
        mm_.SetLocalWorkspace(bWs_.Get<uint8_t>());
    }
    __aicore__ inline void Process()
    {
        // [2026-11-30] per-forward 220+ 次 per-head 单块 GEMM 的主要开销是
        // 「每 launch 只用 1 个核」：原实现忽略 blockIdx。这里按 (M-tile, N-tile)
        // 任务表把每个 (M,N) 子块分给不同 block；K 维归约顺序不变 ⇒ 逐元素 bit 等价。
        const int64_t tilesM = (M_ + mt_ - 1) / mt_;
        const int64_t tilesN = (N_ + nt_ - 1) / nt_;
        const int64_t tasks = tilesM * tilesN;
        for (int64_t t = GetBlockIdx(); t < tasks; t += GetBlockNum()) {
            const int64_t mi = t / tilesN;
            const int64_t ni = t - mi * tilesN;
            const int32_t mr = static_cast<int32_t>((M_ - mi * mt_ < mt_) ? (M_ - mi * mt_) : mt_);
            const int32_t nr = static_cast<int32_t>((N_ - ni * nt_ < nt_) ? (N_ - ni * nt_) : nt_);
            mm_.SetOrgShape(static_cast<int32_t>(M_), static_cast<int32_t>(N_), static_cast<int32_t>(K_));
            mm_.SetSingleShape(mr, nr, static_cast<int32_t>(K_));
            mm_.SetTensorA(aGM_[mi * mt_ * K_], false);
            mm_.SetTensorB(bGM_[ni * nt_ * K_], true);
            mm_.IterateAll(yGM_[mi * mt_ * N_ + ni * nt_]);
        }
        mm_.End();
    }
private:
    GlobalTensor<half> aGM_, bGM_;
    GlobalTensor<float> yGM_;
    TBuf<TPosition::VECCALC> bTiling_, bWs_, bNd2Nz_;
    TCubeTiling cubeTiling_;
    MatmulImpl<GmA, GmBT, GmC, MmBias> mm_;
    TPipe *pipe_{nullptr};
    int64_t M_{0}, N_{0}, K_{0}, mt_{128}, nt_{128};
};
```

`BsaGemmAT`：

```cpp
class BsaGemmAT {
public:
    __aicore__ inline void Init(GM_ADDR a, GM_ADDR b, GM_ADDR y, GM_ADDR tiling, int64_t M, int64_t N,
                                int64_t K, int64_t mt, int64_t nt, TPipe *pipe)
    {
        aGM_.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(a));
        bGM_.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(b));
        yGM_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(y));
        M_ = M; N_ = N; K_ = K; mt_ = mt; nt_ = nt;
        pipe_ = pipe;
        pipe_->InitBuffer(bNd2Nz_, 8192);
        pipe_->InitBuffer(bTiling_, 256);
        pipe_->InitBuffer(bWs_, 32 * 1024);
        FetchTiling(bTiling_, tiling, &cubeTiling_);
        mm_.SetSubBlockIdx(0);
        mm_.Init(&cubeTiling_, pipe_);
        mm_.SetLocalWorkspace(bWs_.Get<uint8_t>());
    }
    __aicore__ inline void Process()
    {
        const int64_t tilesM = (M_ + mt_ - 1) / mt_;
        const int64_t tilesN = (N_ + nt_ - 1) / nt_;
        const int64_t tasks = tilesM * tilesN;
        for (int64_t t = GetBlockIdx(); t < tasks; t += GetBlockNum()) {
            const int64_t mi = t / tilesN;
            const int64_t ni = t - mi * tilesN;
            const int32_t mr = static_cast<int32_t>((M_ - mi * mt_ < mt_) ? (M_ - mi * mt_) : mt_);
            const int32_t nr = static_cast<int32_t>((N_ - ni * nt_ < nt_) ? (N_ - ni * nt_) : nt_);
            mm_.SetOrgShape(static_cast<int32_t>(M_), static_cast<int32_t>(N_), static_cast<int32_t>(K_));
            mm_.SetSingleShape(mr, nr, static_cast<int32_t>(K_));
            // A is [K, M] (transposed view): the M offset is an element offset;
            // B is [K, N]: the N offset is an element offset.
            mm_.SetTensorA(aGM_[mi * mt_], true);
            mm_.SetTensorB(bGM_[ni * nt_], false);
            mm_.IterateAll(yGM_[mi * mt_ * N_ + ni * nt_]);
        }
        mm_.End();
    }
```

`BsaGemmNN`：

```cpp
class BsaGemmNN {
public:
    __aicore__ inline void Init(GM_ADDR a, GM_ADDR b, GM_ADDR y, GM_ADDR tiling, int64_t M, int64_t N,
                                int64_t K, int64_t mt, int64_t nt, TPipe *pipe)
    {
        aGM_.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(a));
        bGM_.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(b));
        yGM_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(y));
        M_ = M; N_ = N; K_ = K; mt_ = mt; nt_ = nt;
        pipe_ = pipe;
        pipe_->InitBuffer(bNd2Nz_, 8192);
        pipe_->InitBuffer(bTiling_, 256);
        pipe_->InitBuffer(bWs_, 32 * 1024);
        FetchTiling(bTiling_, tiling, &cubeTiling_);
        mm_.SetSubBlockIdx(0);
        mm_.Init(&cubeTiling_, pipe_);
        mm_.SetLocalWorkspace(bWs_.Get<uint8_t>());
    }
    __aicore__ inline void Process()
    {
        const int64_t tilesM = (M_ + mt_ - 1) / mt_;
        const int64_t tilesN = (N_ + nt_ - 1) / nt_;
        const int64_t tasks = tilesM * tilesN;
        for (int64_t t = GetBlockIdx(); t < tasks; t += GetBlockNum()) {
            const int64_t mi = t / tilesN;
            const int64_t ni = t - mi * tilesN;
            const int32_t mr = static_cast<int32_t>((M_ - mi * mt_ < mt_) ? (M_ - mi * mt_) : mt_);
            const int32_t nr = static_cast<int32_t>((N_ - ni * nt_ < nt_) ? (N_ - ni * nt_) : nt_);
            mm_.SetOrgShape(static_cast<int32_t>(M_), static_cast<int32_t>(N_), static_cast<int32_t>(K_));
            mm_.SetSingleShape(mr, nr, static_cast<int32_t>(K_));
            mm_.SetTensorA(aGM_[mi * mt_ * K_], false);
            mm_.SetTensorB(bGM_[ni * nt_], false);
            mm_.IterateAll(yGM_[mi * mt_ * N_ + ni * nt_]);
        }
        mm_.End();
    }
```

Host 侧：blockDim 由任务数决定，`mt = nt = 128`：

```cpp
    // [2026-11-30] blockDim 由 (M-tile x N-tile) 任务数决定（kernel 内按 blockIdx
    // 取任务）；原实现 bd=ceil(M/128) 且 kernel 忽略 blockIdx ⇒ per-head GEMM 单核。
    const int64_t kMt = 128, kNt = 128;
    auto tiles_of = [&](int64_t M, int64_t N) {
        return ((M + kMt - 1) / kMt) * ((N + kNt - 1) / kNt);
    };
    auto launch_nt = [&](void *ap, void *bp, at::Tensor &y, int64_t M, int64_t N, int64_t K) {
        uint32_t bd = bd_for(tiles_of(M, N));
        void *yp = y.data_ptr();
        void *tp = get_tiling(q, M, N, K, false, true).data_ptr();
        int64_t Mv = M, Nv = N, Kv = K, mtv = kMt, ntv = kNt;
        EXEC_KERNEL_CMD(bsa_gemm_nt, bd, ap, bp, yp, tp, Mv, Nv, Kv, mtv, ntv);
    };
    auto launch_at = [&](void *ap, void *bp, at::Tensor &y, int64_t M, int64_t N, int64_t K) {
        uint32_t bd = bd_for(tiles_of(M, N));
        void *yp = y.data_ptr();
        void *tp = get_tiling(q, M, N, K, true, false).data_ptr();
        int64_t Mv = M, Nv = N, Kv = K, mtv = kMt, ntv = kNt;
        EXEC_KERNEL_CMD(bsa_gemm_at, bd, ap, bp, yp, tp, Mv, Nv, Kv, mtv, ntv);
    };
    auto launch_nn = [&](void *ap, void *bp, at::Tensor &y, int64_t M, int64_t N, int64_t K) {
        uint32_t bd = bd_for(tiles_of(M, N));
        void *yp = y.data_ptr();
        void *tp = get_tiling(q, M, N, K, false, false).data_ptr();
        int64_t Mv = M, Nv = N, Kv = K, mtv = kMt, ntv = kNt;
        EXEC_KERNEL_CMD(bsa_gemm_nn, bd, ap, bp, yp, tp, Mv, Nv, Kv, mtv, ntv);
    };
```

C 的 ND 行 stride 仍取 tiling 的 org N（全 N），子块写地址为 `yGM_[mi*mt_*N_ + ni*nt_]`；A/B 的基址按各自存储布局偏移（NT：`mi*mt_*K_` / `ni*nt_*K_`；AT：`mi*mt_` / `ni*nt_`；NN：`mi*mt_*K_` / `ni*nt_`）。`SetOrgShape` 保持全 shape 作为 stride 参考，`SetSingleShape(mr,nr,K)` 给出实际子块 extent。

## 系统信息

- 目标平台：Ascend310P3（dav-m200），CANN 9.0.0，`SOC_VERSION=Ascend310P3`
- 文件：`op_kernel/bsa_bwd.cpp`（`BsaGemmNT/AT/NN` 及其 entry）、`op_host/block_sparse_attn_bwd.cpp`（`launch_nt/at/nn`、`make_tiling`）
- Tiling：`make_tiling` 用 `SetFixSplit(bm=64, bn=64, bk=64)`（M/N/K<64 时取实际值，最小 16）
- 构建：`build/` 下 `source set_env.sh && make -j8`，再 `cp build/bsa_ext*.so bsa_kernel/_kernel.so`
- 精度：`scripts/prec_run.py precision/bwd_precision_tiled_20261130.json <cases>`（dq/dk/dv 三路独立判定）

## 设计决策

- 保留全 shape 的 `SetOrgShape`，只偏移 A/B/C 基址 + `SetSingleShape(mr,nr,K)`，而不是为每个子块重建 tiling：这样 baseK 与 K 归约顺序不变，风险最小；该模式与工程里已验证的 `sa_gemm` 局部 tile 用法一致。
- 取 `mt = nt = 128`（tiling 的 baseM/baseN=64，即每个任务 2×2 个 base 块）。
- 被放弃的方案：把 per-head 的 220 次 launch 改写成 grouped GEMM / 单 launch 任务表。收益可能更大，但改动面与 507015 风险更高；本次先用 tile 并行把每个 GEMM 从 1 核扩到最多 8 核。
- 任务分配用 `for (t = GetBlockIdx(); t < tasks; t += GetBlockNum())`，与工程内其他 kernel 的 block 循环一致。

## 验证信号

来源：2026-11-30 在 Ascend310P3 上给 BlockSparseAttnBwd 做 GEMM 分块优化的门径校验、精度回归与性能实测。

- 门径逐位校验（cases 0/4/6/7/14/37）：5/6 个 case 的 `impl-vs-compose` 全部 `maxabs=0`；case6（exact_streaming）的 dk/dv 出现 20/15 个元素、1–2 ulp 的差异（`maxabs` 1.95e-3 / 3.91e-3）（来源平台：310P；证据等级：tool_observed）。
- 全量精度回归：50/50 PASS（dq/dk/dv 三路独立；47 例 `max=0`，case6 dk/dv 在容差内，matched=1.0）（来源平台：310P；证据等级：tool_observed）。
- 性能：同一 case 相对分块前构建 —— case6 约 2.17×、case10 约 1.30×、case37 约 1.89×（参照=分块前同一实现；来源平台：310P；证据等级：tool_observed）。
- 12 例代表集 geomean 1.150×（相对同一最快忠实拼接参考 compose，12/12 有效；分块前同参考为 0.785×）（来源平台：310P；证据等级：tool_observed）。

## 性能影响

- 同一算子内相对代价：相对分块前构建，GEMM 分块后 12 例 geomean 从 0.785× 提升到 1.150×（参照=同一最快忠实拼接 compose，310P）；逐 case 相对分块前最高约 2.2×。
- 分块不改变 per-head launch 次数（仍 220 次/forward），只是让每次 GEMM 能用满最多 8 个核。

## 失效边界

- case6（exact_streaming）的 dk/dv 出现 1–2 ulp、20/15 个元素的差异：外部 M-tile 拆分并不保证逐位等价。不要以“K 归约顺序不变 ⇒ bit-exact”作通用假设；对逐位敏感的算子必须逐 case 验证。
- C 子块写地址依赖 MatmulImpl 用 tiling 的 org N 作为 ND 行 stride；换 API/格式（如 NZ、UB 输出）需重新验证。
- 只在 310P / BlockSparseAttnBwd 验证；其他平台/算子未验证。
- 未决项（优先）：`bsa_store3`（约占 case6 单次 forward 15%）与 `bsa_prep`（约 7%）仍是 per-head/per-row 粒度，是下一个测量点；若要继续压缩，应评估 grouped GEMM / 单 launch 任务表，并保持 507015 稳定性。

## 坏实践

- 只给 blockDim 而不在 kernel 内用 `GetBlockIdx()` 分配任务：多给的核不会干活，per-head GEMM 永远单核。
- 用 `bd = ceil(M/128)` 作为“并行度”的错觉：M 小于 128 时并行度为 1，launch 数再多也救不了。
- 认为 tile 拆分一定 bit-exact：本例 case6 证明会有 1–2 ulp 差异，必须走精度门。

## 预防

- 写 GEMM kernel 时先确认 `Process()` 是否消费 `GetBlockIdx()`；host 的 blockDim 必须由任务数（而非单个维度的大小）决定。
- 对 per-head/per-batch 的小 GEMM，先 profile 单次 launch 的 Block Num 与耗时，再决定是否 tile 并行或 grouped。
- 外部 tile 化后逐 case 对比精度，不假设归约顺序等价；对 1–2 ulp 差异用 npubench 门而非逐位门判定。
