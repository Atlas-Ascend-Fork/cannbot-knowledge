---
type: "Runbook"
title: "C-in-GM NZ GEMM 消除整片 C tile 污染"
description: "MatmulImpl GM-ND C 路径偶发丢失单个 64×64 C tile；改用 NZ pack 操作数 + C 连续 GM 的 GEMM 后固定权重 120/80 次零损坏。"
tags: [task.debugging, task.migration, topic.implementation.api_layer.high_level_api, topic.programming_model.execution_unit.cube, topic.data_movement.layout_transform]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: ["310p"]
---

# C-in-GM NZ GEMM 消除 MatmulImpl 整片 C tile 污染

## 现象

在 55_OutlookAttention 的 310P（dav-m200，CANN 9.0.0）优化中，3 个 Linear 由自研 `ol_linear` kernel 执行：GM 上 fp16 的 A/B 操作数 + `MatmulImpl<GmA, GmBT, GmC, GmBias>`（C 为 GM ND fp32），host 侧按 128 行切片、每核每次 launch 恰好一次 `IterateAll`。该实现性能达标（12-case 路线高于目标），但全量精度出现随运行漂移的整片损坏：

- 入口基线两次全量精度失败集不同（48/50 与 47/50，第二次多出一例 bf16 的整片局部损坏）；
- 交付候选 C2 的两次全量也出现不同 case 的整片污染（case11/20/33/42 等，maxabs 0.3–10.8、数千到数万 viol，且换 run 就换 case）；
- 单核回退对照同样能复现（说明不是多核调度引入）。

固定权重 `diag_race`（同一进程同一个 model 实例重复跑同一 case，比较各 stage 与第一次是否逐位一致）把首个分歧定位到 `ol_linear` 的 C 输出：

```
run 4 FINAL DIFFERS
   FINAL      maxabs=1.01367 ndiff=4027 / 9950208
     rows n=63 min=2880 max=2943 | cols n=64 min=960 max=1023
     col64 blocks hit 1 -> [15]
run 34 FINAL DIFFERS
   vProj      maxabs=1.26478 ndiff=1984 / 9950208
     rows n=31 min=2496 max=2550 | cols n=64 min=0 max=63
corruption events: 3 / 35 runs
```

损坏区域是一个 64 行 × 64 列（或 64 列块 × 若干行）的 C tile，`attn` linear（N 很小）从不损坏，只有大 N 的 projection linear 损坏。A1/A2/A3/A4 四个 config/tiling 消融（enUnitFlag=false 二进制不变、enableUBReuse=false 恶化、SetDoubleBuffer(c) 被忽略、一 C tile 一次 IterateAll 仍残余 1/100）都没能消除它。

最后的修复不是继续调 MatmulImpl 的 config，而是换数据通路：把 A/B 预打包成 NZ（L1-mirror）格式、C 放在连续 GM（fp32），按 128×128 task 每 task 一次同步 `IterateAll`，每 task 后 `PipeBarrier<PIPE_ALL>()`。该 C-in-GM NZ GEMM 是从同平台另一个算子（47_DoubleAttention 的 `da_gemm_nzgm32`）移植的已验证配方。换路径后：

- 4-case sanity 4/4 PASS（matched 0.9995–0.9999，MERE ~1e-5）；
- identity-weight 探针逐位精确（0/16384、0/8192 wrong）；
- 固定权重 diag_race：case11 120 次、case38 80 次 `no corruption`；
- 最终二进制上再跑 40/40 + 40/40，仍零损坏；
- 全量 50-case ×3 的 ambient 类损坏全部消失，只剩 fp32 边际三例。

## 适用场景

- 工程形态：kernel 直调（自研 AscendC kernel）+ host 侧原生扩展调用；310P 上自研 GEMM 的 C 通路替换。
- API 路径：`MatmulType<GM, CubeFormat::NZ, half, ...>`、`MatmulImpl<MmAnz, MmBnzT, MmCgm32, GmBias>`、`SetOrgShape/SetSingleShape/SetTensorA/SetTensorB/SetBias/IterateAll`；host `MatmulApiTiling` 的 NZ A/B + GM ND C tiling；NZ pack kernel。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200 / `__NPU_ARCH__==2002`）+ CANN 9.0.0。
- 适用粒度：`operator_family`（310P 上所有用 MatmulImpl GM-ND C 且遇到同类整片 C tile 偶发损坏、或需要稳定 C 输出的自研 GEMM）。
- 路线优先级：`recommended_fastpath`（在本 trace 中同时消除了 ambient 损坏并提升 12-case geomean：A6 相对 C2 路线约 1.05×，同一 12-case、同一 310P）。
- 明确不适用/未验证：其它 SoC/架构的 NZ 布局与 stride 约定不同，未验证；K 不是 16 的倍数时必须补齐（见“NZ 打包的 K 16 对齐”注意事项），orgM 未 16 对齐时必须按 [orgM 16 对齐卡](nz_gemm_orgm_16_alignment.md) 补齐运行。

## 根因

MatmulImpl 的 GM-ND C 输出路径（默认 schedule）在本平台会把 C tile 暂存到 UB 并经 fixpipe/cube→vector 握手写回 GM；`diag_race` 观测到的损坏形态是“单个 64×64 C tile 的值被混淆/丢失”，且相同输入重复跑时有时正确有时错误——说明问题在 API 内部的 C 暂存/读出通路，而不是用户的 A/B 数据或数学。A1–A4 的消融进一步表明该路径的 config 旋钮（UnitFlag、UB reuse、L0C 双缓冲）要么不生效、要么不足；而“每 C tile 一次 IterateAll”仍留 1/100 残余。

C-in-GM NZ 路径把 C 直接写成连续 GM（行 pitch = 运行时 orgN），不经过 API 管理的 UB C 暂存；A/B 走预打包的 NZ，避免了每次调用的 ND→NZ 软件模拟。于是“C 暂存与下一 tile 计算/操作数暂存”的那条竞争链被整体移除。机制上的关键点是：**修复点是数据通路（C 放哪里、操作数什么格式），不是同步旋钮。**

## 解决配方

Before（C2 的 GM-ND 线性，kernel + host 关键片段）：

```cpp
// op_kernel/outlook_attention.cpp（C2）
class OlLinear {
public:
    __aicore__ inline void Init(GM_ADDR x, GM_ADDR w, GM_ADDR bias, GM_ADDR y, GM_ADDR tiling,
                                int64_t M, int64_t N, int64_t K, int64_t mt, int64_t hasBias = 1,
                                TPipe *pipe = nullptr)
    {
        xGM_.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(x));
        wGM_.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(w));
        yGM_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(y));
        hasBias_ = hasBias;
        if (hasBias != 0) {
            bGM_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(bias));
        }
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
        if (hasBias_ != 0) {
            mm_.SetBias(bGM_);
        }
        const int64_t tilesM = (M_ + mt_ - 1) / mt_;
        for (int64_t task = GetBlockIdx(); task < tilesM; task += GetBlockNum()) {
            const int64_t m0 = task * mt_;
            const int32_t mcur = static_cast<int32_t>(M_ - m0 < mt_ ? M_ - m0 : mt_);
            mm_.SetOrgShape(mcur, static_cast<int32_t>(N_), static_cast<int32_t>(K_));
            mm_.SetSingleShape(mcur, static_cast<int32_t>(N_), static_cast<int32_t>(K_));
            mm_.SetTensorA(xGM_[m0 * K_], false);
            mm_.SetTensorB(wGM_[0], true);
            mm_.IterateAll(yGM_[m0 * N_]);
            PipeBarrier<PIPE_ALL>();   // fixpipe of this tile must land before the next
        }
        mm_.End();
    }
private:
    GlobalTensor<half> xGM_, wGM_;
    GlobalTensor<float> bGM_, yGM_;
    TBuf<TPosition::VECCALC> bTiling_, bWs_, bNd2Nz_;
    TCubeTiling cubeTiling_;
    MatmulImpl<GmA, GmBT, GmC, GmBias> mm_;
    TPipe *pipe_{nullptr};
    int64_t M_{0}, N_{0}, K_{0}, mt_{MT}, hasBias_{1};
};
```

```cpp
// op_host/outlook_attention.cpp（C2 的 launch_linear）
auto launch_linear = [&](const at::Tensor &src, const at::Tensor &wt, const at::Tensor &bias,
                         at::Tensor &dst, int64_t M, int64_t N, int64_t K) {
    constexpr int64_t kSlice = 128;
    constexpr int64_t kChunk = 8;
    const auto &til = get_tiling(x, kSlice, N, K, 1, true);
    void *tP = til.data_ptr();
    void *wP = wt.data_ptr();
    void *bP = bias.data_ptr();
    int64_t hb = 1;
    const int64_t tilesM = (M + kSlice - 1) / kSlice;
    for (int64_t t0 = 0; t0 < tilesM; t0 += kChunk) {
        const int64_t ntiles = std::min<int64_t>(kChunk, tilesM - t0);
        const int64_t m0 = t0 * kSlice;
        const int64_t mcur = std::min<int64_t>(M - m0, ntiles * kSlice);
        uint32_t bd = static_cast<uint32_t>(std::min<int64_t>(cores, ntiles));
        void *xP = static_cast<char *>(src.data_ptr()) + m0 * K * 2;
        void *yP = static_cast<char *>(dst.data_ptr()) + m0 * N * 4;
        int64_t Mv = mcur, Nv = N, Kv = K, mtv = kSlice;
        EXEC_KERNEL_CMD(ol_linear, bd, xP, wP, bP, yP, tP, Mv, Nv, Kv, mtv, hb);
    }
};
```

After（A6：NZ pack + C-in-GM GEMM；kernel 完整实现）：

```cpp
// op_kernel/outlook_attention.cpp
using MmAnz = MatmulType<TPosition::GM, CubeFormat::NZ, half, false>;
using MmBnzT = MatmulType<TPosition::GM, CubeFormat::NZ, half, true>;
using MmCgm32 = MatmulType<TPosition::GM, CubeFormat::ND, float>;

// ============================================================ ol_gemm_nz
// C[M,N] fp32 (GM, row pitch = runtime orgN) = A[M,K] half @ B[N,K]^T half.
// A and B are the L1-mirror NZ packs (op47 da_gemm_nzgm32 recipe):
// A NZ addr = (k/16)*alignedOrgM*16 + m*16 + (k%16),
// B NZ addr = (k/16)*alignedOrgN*16 + n*16 + (k%16); rows [M,alignedOrgM) and
// [N,alignedOrgN) are zero in the packs.  C in GM has no UB workspace staging,
// which is where the sporadic ND-path corruption and the VECALC-C stride bug
// (GetDstStride = runtime orgN != tile) both lived.
__aicore__ inline void OlGemmNzBody(GM_ADDR aGm, GM_ADDR bGm, GM_ADDR cGm, GM_ADDR biasGm,
                                    GM_ADDR tilingGm, int64_t groups, int64_t mm, int64_t nn,
                                    int64_t kk, int64_t aBatch, int64_t bBatch, int64_t cPitch,
                                    int64_t cBatch, int64_t tile, int64_t useBias)
{
    GlobalTensor<half> gA;
    GlobalTensor<half> gB;
    GlobalTensor<float> gC;
    GlobalTensor<float> gBias;
    gA.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(aGm));
    gB.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(bGm));
    gC.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(cGm));
    gBias.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(biasGm));

    TPipe pipe;
    TBuf<TPosition::VECCALC> bTiling;
    TBuf<TPosition::VECCALC> bWs;
    pipe.InitBuffer(bTiling, 256);
    pipe.InitBuffer(bWs, 32 * 1024);   // op47 WS_BYTES (C in GM: no ND2NZ staging)

    MatmulImpl<MmAnz, MmBnzT, MmCgm32, GmBias> mmx;
    TCubeTiling ct;
    FetchTiling(bTiling, tilingGm, &ct);
    mmx.SetSubBlockIdx(0);
    mmx.Init(&ct, &pipe);
    mmx.SetLocalWorkspace(bWs.Get<uint8_t>());

    const int32_t NT = static_cast<int32_t>(tile);
    const int32_t MT = NT;
    const int64_t mt = (mm + MT - 1) / MT;
    const int64_t nt = (nn + NT - 1) / NT;
    const int64_t perGroup = mt * nt;
    const int64_t nTasks = groups * perGroup;
    const int64_t step = static_cast<int64_t>(GetBlockNum());

    for (int64_t tk = static_cast<int64_t>(GetBlockIdx()); tk < nTasks; tk += step) {
        const int64_t g = tk / perGroup;
        const int64_t rem = tk - g * perGroup;
        const int64_t mi = rem / nt;
        const int64_t ni = rem - mi * nt;
        const int64_t m0 = mi * MT;
        const int64_t n0 = ni * NT;
        const int32_t mr = static_cast<int32_t>(mm - m0 < MT ? mm - m0 : MT);
        int64_t nr = nn - n0;
        if (nr > NT) {
            nr = NT;
        }
        mmx.SetOrgShape(static_cast<int32_t>(mm), static_cast<int32_t>(nn),
                        static_cast<int32_t>(kk));
        mmx.SetSingleShape(mr, static_cast<int32_t>(nr), static_cast<int32_t>(kk));
        mmx.SetTensorA(gA[g * aBatch + m0 * 16], false);
        mmx.SetTensorB(gB[g * bBatch + n0 * 16], true);
        if (useBias != 0) {
            mmx.SetBias(gBias[n0]);
        }
        mmx.IterateAll(gC[g * cBatch + m0 * cPitch + n0]);
        PipeBarrier<PIPE_ALL>();
    }
    mmx.End();
}

// ============================================================ ol_pack_rows
// src [b, dataRows, cols] (row pitch srcPitch, batch pitch srcBatch) ->
// dst [b, cols/16, rowspad, 16], dst[b,q,r,j] = src[b,r,16q+j]; destination
// rows [dataRows, rowspad) are zeroed.  16-element quanta and dst rows are
// 32B-aligned; cols must be a multiple of 16.
__aicore__ inline void OlPackRowsBody(GM_ADDR srcGm, GM_ADDR dstGm, int64_t b, int64_t dataRows,
                                      int64_t rowspad, int64_t cols, int64_t srcPitch,
                                      int64_t srcBatch)
{
    GlobalTensor<half> gS;
    GlobalTensor<half> gD;
    gS.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(srcGm));
    gD.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(dstGm));

    const int64_t qn = cols / 16;
    constexpr int64_t kRows = 1024;
    const int64_t nCh = (dataRows + kRows - 1) / kRows;
    const int64_t tasks = b * qn * nCh;
    const int64_t step = static_cast<int64_t>(GetBlockNum());
    const uint16_t srcStride = static_cast<uint16_t>((srcPitch - 16) * 2 / 32);

    TPipe pipe;
    TBuf<TPosition::VECCALC> bH;
    TBuf<TPosition::VECCALC> bZ;
    pipe.InitBuffer(bH, static_cast<uint32_t>(kRows * 16 * sizeof(half)));
    pipe.InitBuffer(bZ, 512 * sizeof(half));
    LocalTensor<half> uh = bH.Get<half>();
    LocalTensor<half> zero = bZ.Get<half>();
    Duplicate(zero, static_cast<half>(0.0), 512);
    PipeBarrier<PIPE_V>();

    for (int64_t tk = static_cast<int64_t>(GetBlockIdx()); tk < tasks; tk += step) {
        const int64_t bb = tk / (qn * nCh);
        const int64_t rem = tk - bb * (qn * nCh);
        const int64_t qq = rem / nCh;
        const int64_t cc = rem - qq * nCh;
        const int64_t r0 = cc * kRows;
        const int32_t rc = static_cast<int32_t>((dataRows - r0 > kRows) ? kRows : (dataRows - r0));
        const int64_t sOff = bb * srcBatch + r0 * srcPitch + 16 * qq;
        const int64_t dOff = bb * qn * rowspad * 16 + qq * rowspad * 16 + r0 * 16;
        DataCopyParams p;
        p.blockCount = static_cast<uint16_t>(rc);
        p.blockLen = 1;
        p.srcStride = srcStride;
        p.dstStride = 0;
        DataCopy(uh, gS[sOff], p);
        SetFlag<HardEvent::MTE2_MTE3>(0);
        WaitFlag<HardEvent::MTE2_MTE3>(0);
        DataCopy(gD[dOff], uh, static_cast<uint32_t>(rc) * 16);
        SetFlag<HardEvent::MTE3_MTE2>(0);
        WaitFlag<HardEvent::MTE3_MTE2>(0);
        if (cc == nCh - 1 && rowspad > dataRows) {
            const int64_t tail = (rowspad - dataRows) * 16;
            DataCopy(gD[dOff + static_cast<int64_t>(dataRows - r0) * 16], zero,
                     static_cast<uint32_t>(tail));
            SetFlag<HardEvent::MTE3_MTE2>(0);
            WaitFlag<HardEvent::MTE3_MTE2>(0);
        }
    }
}

extern "C" __global__ __aicore__ void ol_gemm_nz(GM_ADDR a, GM_ADDR b, GM_ADDR c, GM_ADDR bias,
                                                 GM_ADDR tiling, int64_t groups, int64_t mm,
                                                 int64_t nn, int64_t kk, int64_t aBatch,
                                                 int64_t bBatch, int64_t cPitch, int64_t cBatch,
                                                 int64_t tile, int64_t useBias)
{
    OlGemmNzBody(a, b, c, bias, tiling, groups, mm, nn, kk, aBatch, bBatch, cPitch, cBatch, tile,
                 useBias);
}

extern "C" __global__ __aicore__ void ol_pack_rows(GM_ADDR src, GM_ADDR dst, int64_t b,
                                                   int64_t dataRows, int64_t rowspad, int64_t cols,
                                                   int64_t srcPitch, int64_t srcBatch)
{
    OlPackRowsBody(src, dst, b, dataRows, rowspad, cols, srcPitch, srcBatch);
}
```

After（A6 host：NZ tiling、pack 启动、权重 NZ 缓存、线性调用）：

```cpp
// op_host/outlook_attention.cpp
constexpr int64_t kNzTile = 128;
constexpr int64_t kNzBaseK = 64;

at::Tensor make_tiling_nzgm(const at::TensorOptions &options, int64_t mm, int64_t nn, int64_t kk,
                            int64_t tile, bool fixBias, bool bTrans)
{
    auto *platform = platform_ascendc::PlatformAscendCManager::GetInstance();
    TORCH_CHECK(platform != nullptr, "PlatformAscendCManager unavailable");
    matmul_tiling::MatmulApiTiling mmt(*platform);
    mmt.SetAType(matmul_tiling::TPosition::GM, matmul_tiling::CubeFormat::NZ,
                 matmul_tiling::DataType::DT_FLOAT16, false);
    mmt.SetBType(matmul_tiling::TPosition::GM, matmul_tiling::CubeFormat::NZ,
                 matmul_tiling::DataType::DT_FLOAT16, bTrans);
    mmt.SetCType(matmul_tiling::TPosition::GM, matmul_tiling::CubeFormat::ND,
                 matmul_tiling::DataType::DT_FLOAT);
    mmt.SetBias(fixBias);
    mmt.SetOrgShape(mm, nn, kk);
    mmt.SetShape(tile, tile, kk);
    mmt.SetBufferSpace(-1, -1, -1);
    mmt.SetFixSplit(tile, tile, kNzBaseK);
    AscendC::tiling::TCubeTiling t;
    const int64_t rc = mmt.GetTiling(t);
    TORCH_CHECK(rc != -1, "nzgm matmul tiling computation failed");
    const size_t bytes = sizeof(AscendC::tiling::TCubeTiling);
    TORCH_CHECK(bytes <= 256, "TCubeTiling larger than 256B");
    std::vector<uint8_t> host(256, 0);
    std::memcpy(host.data(), &t, bytes);
    auto cpu = at::from_blob(host.data(), {256}, at::TensorOptions().dtype(at::kByte)).clone();
    auto dev = at::empty({256}, options.dtype(at::kByte));
    dev.copy_(cpu);
    return dev;
}

// src [rows, cols] half (row pitch srcPitch) -> NZ pack [cols/16, rowspad, 16]
void launch_pack_rows(const at::Tensor &dst, const at::Tensor &src, int64_t rows, int64_t rowspad,
                      int64_t cols, int64_t srcPitch)
{
    const int64_t tasks = (cols / 16) * ((rows + 1023) / 1024);
    uint32_t bd = static_cast<uint32_t>(std::min<int64_t>(8, std::max<int64_t>(1, tasks)));
    void *sP = src.data_ptr();
    void *dP = dst.data_ptr();
    const int64_t b = 1, srcBatch = 0;
    EXEC_KERNEL_CMD(ol_pack_rows, bd, sP, dP, b, rows, rowspad, cols, srcPitch, srcBatch);
}

struct NzPackEntry {
    at::Tensor src;
    at::Tensor nz;
};

at::Tensor cached_weight_nz(const at::Tensor &src, int64_t rows, int64_t cols,
                            const std::function<at::Tensor(int64_t)> &buildPadded)
{
    using Key = std::tuple<int64_t, int64_t, int64_t, int, int>;
    static std::mutex mtx;
    static std::map<Key, NzPackEntry> cache;
    const Key key(src.data_ptr(), rows, cols, static_cast<int>(src.scalar_type()),
                  src.get_device());
    std::lock_guard<std::mutex> lock(mtx);
    auto it = cache.find(key);
    if (it != cache.end()) {
        return it->second.nz;
    }
    at::Tensor padded = buildPadded(cols);   // [rows, cols] half, zero-filled pads
    const int64_t rowspad = (rows + 15) / 16 * 16;
    at::Tensor nz = at::empty({cols / 16, rowspad, 16}, padded.options());
    c10_npu::npuSynchronizeDevice();   // OL-66: zero-fill/copies visible to the raw launch
    launch_pack_rows(nz, padded, rows, rowspad, cols, cols);
    if (cache.size() >= 24) {
        cache.erase(cache.begin());
    }
    auto ins = cache.emplace(key, NzPackEntry{src, nz}).first;
    return ins->second.nz;
}

// A6: NZ-operand GEMM with C in GM (op47 da_gemm_nzgm32 recipe).  A is the
// activation packed per call; B is the head-padded weight packed once and
// cached on the source tensor.  C is contiguous GM with pitch N.
auto launch_linear = [&](const at::Tensor &src, const at::Tensor &wtSrc,
                         const std::function<at::Tensor(int64_t)> &wtNz,
                         int64_t wtRows, const at::Tensor &bias, at::Tensor &dst,
                         int64_t M, int64_t N, int64_t K) {
    const int64_t Kpad = (K + 15) / 16 * 16;
    at::Tensor aSrc = src;
    if (Kpad != K) {
        at::Tensor p = at::zeros({src.size(0), Kpad}, src.options());
        p.narrow(1, 0, K).copy_(src);
        aSrc = p;
        c10_npu::npuSynchronizeDevice();   // OL-66: zero-fill visible to the raw pack
    }
    const int64_t rowspad = (M + 15) / 16 * 16;
    TORCH_CHECK(dst.size(0) >= rowspad, "nz linear dst rows");
    at::Tensor aNz = at::empty({Kpad / 16, rowspad, 16}, src.options());
    launch_pack_rows(aNz, aSrc, M, rowspad, Kpad, Kpad);
    at::Tensor bNz = cached_weight_nz(wtSrc, wtRows, Kpad, wtNz);
    const auto &til = get_tiling_nzgm(src, rowspad, N, Kpad, kNzTile, true, true);
    const int64_t nTasks = ((rowspad + kNzTile - 1) / kNzTile) * ((N + kNzTile - 1) / kNzTile);
    uint32_t bd = static_cast<uint32_t>(std::min<int64_t>(8, std::max<int64_t>(1, nTasks)));
    void *aP = aNz.data_ptr();
    void *bP = bNz.data_ptr();
    void *cP = dst.data_ptr();
    void *biasP = bias.data_ptr();
    void *tP = til.data_ptr();
    int64_t groups = 1, mm = rowspad, nn = N, kk = Kpad, aBatch = 0, bBatch = 0;
    int64_t cPitch = N, cBatch = 0, useBias = 1;
    EXEC_KERNEL_CMD(ol_gemm_nz, bd, aP, bP, cP, biasP, tP, groups, mm, nn, kk, aBatch, bBatch,
                    cPitch, cBatch, kNzTile, useBias);
};
```

注：上面的 `launch_linear` 是最终交付构建（`8d536d81…`，A6.2）的版本——GEMM 的 orgM、tiling、nTasks 全部用 `rowspad`，C 写到 padded 缓冲后由调用点 `narrow(0,0,M)` 返回；这一步是 orgM%16≠0 形状（case21/45）通过的必要条件，详见 [orgM 16 对齐卡](nz_gemm_orgm_16_alignment.md)。

权重侧把原来 host 上的 `zeros + copy_` 布局改成“按 head 块补零的 [rows, Kpad] 半精度张量”，由 `cached_weight_nz` 懒构建并缓存，再交给 pack kernel；三个投影的 builder：

```cpp
const int64_t nLogit = (heads * k2 * k2 + 15) / 16 * 16;
const int64_t cP = std::max<int64_t>(16, (c + 15) / 16 * 16);
auto buildWv = [&](int64_t Kpad) {
    at::Tensor p = at::zeros({innerF, Kpad}, x.options().dtype(at::kHalf));
    at::Tensor w16 = wv.to(at::kHalf);
    for (int64_t hh = 0; hh < heads; ++hh) {
        p.narrow(0, hh * hdP, hd).narrow(1, 0, c).copy_(w16.narrow(0, hh * hd, hd));
    }
    return p;
};
auto buildWa = [&](int64_t Kpad) {
    at::Tensor p = at::zeros({nLogit, Kpad}, x.options().dtype(at::kHalf));
    p.narrow(0, 0, heads * k2 * k2).narrow(1, 0, c).copy_(wa.to(at::kHalf));
    return p;
};
auto buildWp = [&](int64_t Kpad) {
    at::Tensor p = at::zeros({cP, Kpad}, x.options().dtype(at::kHalf));
    at::Tensor w16 = wp.to(at::kHalf);
    for (int64_t hh = 0; hh < heads; ++hh) {
        p.narrow(0, 0, c).narrow(1, hh * hdP, hd).copy_(w16.narrow(1, hh * hd, hd));
    }
    return p;
};
```

## 设计决策

1. **C 放 GM 而不是 UB（VECALC-C）**：本 trace 先试了另一算子“C 在 UB + 显式 strided store”的配方（A5），结果在 orgN != tile 时因 UB acc tile 的行 stride 取运行时 orgN 而整体错位（见 [VECALC-C 卡](vecalc_c_ub_acc_row_stride_runtime_orgn.md)）。C-in-GM 没有这个依赖，是最终选择。
2. **NZ 预打包而不是每次调用走 ND→NZ 软件模拟**：NZ pack 是显式的、可缓存的（权重 pack 只做一次），避免每次 GEMM 调用内部再搬一遍；同时 C-in-GM 的 tiling 能把 `GetDstStride` 固定为运行时 orgN。
3. **每 128×128 task 一次同步 IterateAll + PIPE_ALL**：沿用同平台已验证配方的调度粒度；task 数 = ceil(M/128)×ceil(N/128)，block dim = min(8, nTasks)。
4. **workspace 仍给 32KB**：C 在 GM 时不需要 ND2NZ 的 UB 暂存；这是与前面 `enableUBReuse=false` 需要 4×transLength 的关键区别。
5. **权重 pack 缓存以原始 tensor 的 data_ptr 为 key 并持有源 tensor 强引用**：避免 tensor 释放后指针复用导致命中错误缓存。
6. **A pack 每次调用都做**：激活随 case 变化，无法缓存；pack kernel 用 1024 行一个 UB chunk，16 元素一个 quantum。

## 系统信息

- 工具链：CANN 9.0.0（`source /usr/local/Ascend/cann-9.0.0/set_env.sh`），bisheng `--npu-arch dav-2002`；构建目录 `op_dir/build`，`make -j32`。
- 平台：Ascend310P3（dav-m200，`__NPU_ARCH__==2002`），device 5。
- 目录/文件：`op_kernel/outlook_attention.cpp`（OlGemmNzBody、OlPackRowsBody、ol_gemm_nz/ol_pack_rows 入口）、`op_host/outlook_attention.cpp`（make_tiling_nzgm/get_tiling_nzgm/launch_pack_rows/cached_weight_nz/launch_linear/buildWv/buildWa/buildWp）、`build/`。
- 验证脚本：`scripts/check55.py`（50-case 精度）、`perf/55_OutlookAttention/diag_race.py`（固定权重自一致）、`perf/55_OutlookAttention/diag_identity.py`（identity 权重布局探针）。

## 性能影响

同一算子、同一 12-case 固定集、同一 310P：A6（C-in-GM NZ）路线相对 C2（chunked GM-ND）路线的 geomean 约为 **1.05×**（成对路线对比；绝对分数只作内部 provenance）。小 C 的极小额 case 上 NZ pack 会增加固定开销（该 case 相对 C2 路线约 0.83×），大 M/大 N 的投影因省掉 ND2NZ 而受益。

## 验证信号

以下信号来自 55_OutlookAttention 在 310P/device 5 上的 A6 构建（`8ce9761c…` 与最终 `8d536d81…`）：先在 4 个代表 case 上跑 sanity 和 identity 探针，再用固定权重 diag_race 与全量 50-case 复测，最终在交付二进制上重跑验收。

- 4-case sanity `SUMMARY 4/4 PASS`，matched 0.9995–0.9999、MERE ~1e-5（来源平台：310p；证据等级：tool_observed）。
- identity-weight 探针 `exact-wrong=0/16384 maxabs=0` 与 `exact-wrong=0/8192 maxabs=0`（来源平台：310p；证据等级：tool_observed）。
- 固定权重 diag_race：case11 `no corruption in 120 runs`、case38 `no corruption in 80 runs`；最终二进制上再测 case11/case38 各 `no corruption in 40 runs`（来源平台：310p；证据等级：tool_observed）。
- 全量 50-case ×3 的 ambient 类损坏为 0，失败集只剩 fp32 边际三例（三次分别 47/50、48/50、47/50）（来源平台：310p；证据等级：tool_observed）。
- 交付构建源码与 snapshot 逐文件相同，重建 .so sha256 为 `8d536d81d3299dd41df1c0498c437f58a5acc8e8e8e3645cbfb9b83d240b6a79`（来源平台：310p；证据等级：artifact_verified）。

## 失效边界

- 只在 Ascend310P3（dav-m200）+ CANN 9.0.0 上验证；其它 SoC 的 NZ 约定不同，未验证，推断可迁移需重测 pack 布局与 tiling。
- K 不是 16 的倍数时必须补零到 16 的倍数（Kpad），否则 NZ 的 16 元素 quantum 不完整；本 trace 用 host zeros + copy + `npuSynchronizeDevice` 后 pack。
- orgM 不是 16 的倍数时必须用 rowspad 作为 GEMM 的 orgM 并写 padded C（见 [orgM 16 对齐卡](nz_gemm_orgm_16_alignment.md)）；否则库的 A-NZ stride 与 pack 漂移。
- 小 C/小 M 的极小额 case：多一次 A pack 启动，固定开销占比高；未做专门优化。
- 未决项：bmm 的 `PipeBarrier<PIPE_ALL>` 在该路径是否仍必要未隔离（保留为防御）；OL-66 的 device-wide sync 是否为 pack 正确性必需未隔离（A2c 的 stream sync 也曾通过）。

## 坏实践

- 继续在 MatmulImpl 的 config/tiling 旋钮上找“C tile 竞态”的解：A1–A4 已证明这些旋钮不生效或不足；换 C 的数据通路才是有效修复。
- 把 C 放 UB（VECALC-C）却不检查 orgN 是否等于 tile：行 stride 取运行时 orgN，orgN != tile 时整体错位（详见 [VECALC-C 卡](vecalc_c_ub_acc_row_stride_runtime_orgn.md)）。
- 用 ND 操作数 + 每次调用内部 ND→NZ 模拟，同时抱怨“偶发整片坏”：该路径正是本次要绕开的段。

## 误诊

- 曾把损坏归因于多核 linear 的 launch 竞争；单核回退对照同样复现，排除该假设。
- 曾把 A5 的错位归因于 `transLength` workspace 太小（32KB vs 135168）；后来由“UB acc 行 stride = 运行时 orgN”解释，workspace 理论是误诊（详见 [VECALC-C 卡](vecalc_c_ub_acc_row_stride_runtime_orgn.md)）。
- 曾把跨进程的幅度变化当成“非确定性竞态”；实际是冻结模型用 `hash(key)` 播种、每进程权重不同（详见 [diag_race 卡](../validations/fixed_weight_diag_race_c_tile_localization.md)）。
