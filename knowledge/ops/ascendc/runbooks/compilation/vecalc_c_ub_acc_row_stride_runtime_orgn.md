---
type: "Runbook"
title: "VECALC-C 的 UB acc 行 stride 是运行时 orgN"
description: "C 放 UB 的 MatmulImpl + 显式 strided store 仅在 orgN==tile 时成立；orgN!=tile 时每个 tile 的行 stride 取运行时 orgN，输出按列块错位。"
tags: [task.debugging, topic.implementation.api_layer.high_level_api, topic.data_movement.layout_transform, topic.programming_model.execution_unit.cube]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-07T03:06:41Z'
platforms: ["310p"]
---

# VECALC-C 的 UB acc 行 stride 是运行时 orgN

## 现象

在 55_OutlookAttention 的 310P（dav-m200，CANN 9.0.0）上，为了绕开 MatmulImpl GM-C 路径的偶发 C tile 损坏，agent 做了 A5：移植同平台另一个算子（47_DoubleAttention 的 `da_gemm`）已验证的“C 放 VECCALC（UB）+ 每 128×128 task 一次同步 IterateAll + 显式 strided UB→GM store”配方。kernel 与 host tiling 与对方逐行对齐（C=VECCALC fp32、A/B GM ND half、B transposed、`SetFixSplit(128,128,64)`、每 task `PIPE_ALL`、`StoreTileF32` 用 `NT` 作为 UB 源 pitch）。

第一次构建因 kernel 的 C 类型仍是 `GmC`（GM）而 host tiling 已声明 VECCALC，4 个 case matched 0.006–0.017、MERE ≈9；把 kernel 类型改成

```cpp
using MmCub = MatmulType<TPosition::VECCALC, CubeFormat::ND, float>;   // C in UB
MatmulImpl<GmA, GmBT, MmCub, GmBias> mm_;
```

重新构建后（`2352a107…`）仍是同样量级的灾难：

```
case 11 FAIL matched=0.0173 maxabs=7.711e+00 MERE=9.282e+00 viol=9001978
case 20 FAIL matched=0.0060 maxabs=5.538e+01 MERE=9.362e+00 viol=1753853
case  5 FAIL matched=0.0162 maxabs=6.660e+00 MERE=9.115e+00 viol=2666098
case  0 FAIL matched=0.0163 maxabs=6.551e+00 MERE=8.984e+00 viol=361126
```

用 identity 权重探针解码 C 布局，得到非常有辨识度的形态：每个 128 行 tile 的**第 0–1 行完全正确**，每个 128 列 tile 的**局部列 64–79（16 列 stripe，即 64/192/320…）严重错误**，其余列只有 ~1e-3 的累加噪声；错误段不匹配任何其它行/列块，是真实的布局解读错位。部分合成 shape 还确定性触发设备错误：

```
507015 aicore exception — The DDR address of the MTE instruction is out of range
```

该配方在“C 的 UB acc tile 行 stride 取运行时 orgN（`CopyCubeOutFixpipe::GetDstStride` → `GetOrgWidth` → `GetOrgN`）”的前提下，只有 `orgN == tile` 时 `StoreTileF32(srcPitch=NT)` 才是对的；本算子的 linear 运行 N（innerF / nLogit / cP）通常不等于 128，于是每个 tile 的 store 按错误的行距解释 UB 数据。

## 适用场景

- 工程形态：kernel 直调 + MatmulImpl C=VECCALC（UB）；手动 strided UB→GM store。
- API 路径：`MatmulType<TPosition::VECCALC, CubeFormat::ND, float>`、`IterateAll(LocalTensor<float>)`、`DataCopyParams` 的多行 strided store。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`operator_family`（所有在 310P 上把 C 放 UB 并自己写回 GM 的 GEMM）。
- 路线优先级：`banned`（当 orgN != tile 时；这是“配方不可移植”的负结果）。
- 明确不适用/未验证：`orgN == tile` 的场景可能成立（同平台另一算子的生产路径在该前提下工作）；其它平台 UB 布局约定未验证。
- 增量契约（batch3）：VECALC/ND 与 GM 操作数上分别验证了 N 16 对齐与 tiling-K 契约；见「增量契约一/二」节。基稿的 `orgN != tile` 负结论与这两条契约相互独立。

## 根因

MatmulImpl 在 C=VECCALC 时把 C tile 写进 UB，写入的行 stride 由运行时 org shape 的 N（orgN）决定，而不是由 tiling/请求的 tile 宽度决定。用户若按“tile 宽 = 128”去解析 UB（`srcPitch = NT = 128`），只有当 orgN 恰好等于 128 时才对；orgN 为 448/784/96 等值时，每一行在 UB 中的实际步长是 orgN，store 读到的就是错位的行。由于同一个 tile 内行的错位随列推进累积，表现为“某些 16 列 stripe 严重错、其余列只是数值噪声”的形态；`orgN==tile` 时该依赖消失，所以同配方在另一个算子的某些形状上能工作。

## 尝试实现

```cpp
// op_kernel/outlook_attention.cpp（A5，未采用）
using MmCub = MatmulType<TPosition::VECCALC, CubeFormat::ND, float>;   // C in UB

__aicore__ inline void StoreTileF32(const GlobalTensor<float> &dst, const LocalTensor<float> &src,
                                   int64_t row0, int64_t col0, int32_t nrows, int32_t ncols,
                                   int64_t dstPitch, int32_t srcPitch)
{
    DataCopyParams p;
    p.blockCount = static_cast<uint16_t>(nrows);
    p.blockLen = static_cast<uint16_t>(ncols * sizeof(float) / 32);
    p.srcStride = static_cast<uint16_t>((srcPitch - ncols) * static_cast<int64_t>(sizeof(float)) / 32);
    p.dstStride = static_cast<uint16_t>((dstPitch - ncols) * static_cast<int64_t>(sizeof(float)) / 32);
    DataCopy(dst[row0 * dstPitch + col0], src, p);
}

// Y[M,N] fp32 = X[M,K] fp16 @ W[N,K]^T fp16 + bias[N]
// #47-proven manual-C-handshake recipe: C lives in VECCALC (UB) and is stored to
// GM by an explicit strided DataCopy with a full PIPE_ALL handshake on both
// sides of every 128x128 task tile.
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
        pipe_->InitBuffer(bTiling_, 256);
        pipe_->InitBuffer(bWs_, 32 * 1024);
        FetchTiling(bTiling_, tiling, &cubeTiling_);
        const int32_t MT = static_cast<int32_t>(mt_);
        pipe_->InitBuffer(bAcc_, static_cast<uint32_t>(MT) * static_cast<uint32_t>(MT) * sizeof(float));
        acc_ = bAcc_.Get<float>();
        mm_.SetSubBlockIdx(0);
        mm_.Init(&cubeTiling_, pipe_);
        mm_.SetLocalWorkspace(bWs_.Get<uint8_t>());
    }
    __aicore__ inline void Process()
    {
        const int32_t MT = static_cast<int32_t>(mt_);
        const int32_t NT = MT;
        const int64_t tilesM = (M_ + MT - 1) / MT;
        const int64_t tilesN = (N_ + NT - 1) / NT;
        const int64_t nTasks = tilesM * tilesN;
        const int64_t step = static_cast<int64_t>(GetBlockNum());
        for (int64_t tk = static_cast<int64_t>(GetBlockIdx()); tk < nTasks; tk += step) {
            const int64_t mi = tk / tilesN;
            const int64_t ni = tk - mi * tilesN;
            const int64_t m0 = mi * MT;
            const int64_t n0 = ni * NT;
            const int32_t mr = static_cast<int32_t>(M_ - m0 < MT ? M_ - m0 : MT);
            const int32_t nr = static_cast<int32_t>(N_ - n0 < NT ? N_ - n0 : NT);
            mm_.SetOrgShape(MT, NT, static_cast<int32_t>(K_));
            mm_.SetSingleShape(mr, nr, static_cast<int32_t>(K_));
            mm_.SetTensorA(xGM_[m0 * K_], false);
            mm_.SetTensorB(wGM_[n0 * K_], true);
            if (hasBias_ != 0) {
                mm_.SetBias(bGM_[n0]);
            }
            mm_.IterateAll(acc_);
            PipeBarrier<PIPE_ALL>();   // L0C -> UB readout complete before the store
            StoreTileF32(yGM_, acc_, m0, n0, mr, nr, N_, NT);
            PipeBarrier<PIPE_ALL>();   // MTE3 store complete before the next task
        }
        mm_.End();
    }
private:
    GlobalTensor<half> xGM_, wGM_;
    GlobalTensor<float> bGM_, yGM_;
    TBuf<TPosition::VECCALC> bTiling_, bWs_, bAcc_;
    LocalTensor<float> acc_;
    TCubeTiling cubeTiling_;
    MatmulImpl<GmA, GmBT, MmCub, GmBias> mm_;   // MmCub = VECCALC ND float
    TPipe *pipe_{nullptr};
    int64_t M_{0}, N_{0}, K_{0}, mt_{MT}, hasBias_{1};
};
```

```cpp
// op_host/outlook_attention.cpp（A5）
// #47 da_gemm tiling: A/B GM ND half (B transposed), C VECCALC fp32, fixpipe
// bias, task tile 128x128, baseK=64.
at::Tensor make_tiling_ubc(const at::TensorOptions &options, int64_t K, int64_t tile)
{
    auto *platform = platform_ascendc::PlatformAscendCManager::GetInstance();
    TORCH_CHECK(platform != nullptr, "PlatformAscendCManager unavailable");
    matmul_tiling::MatmulApiTiling mm(*platform);
    mm.SetAType(matmul_tiling::TPosition::GM, matmul_tiling::CubeFormat::ND,
                matmul_tiling::DataType::DT_FLOAT16, false);
    mm.SetBType(matmul_tiling::TPosition::GM, matmul_tiling::CubeFormat::ND,
                matmul_tiling::DataType::DT_FLOAT16, true);
    mm.SetCType(matmul_tiling::TPosition::VECCALC, matmul_tiling::CubeFormat::ND,
                matmul_tiling::DataType::DT_FLOAT);
    mm.SetBias(true);
    mm.SetBiasType(matmul_tiling::TPosition::GM, matmul_tiling::CubeFormat::ND,
                   matmul_tiling::DataType::DT_FLOAT);
    mm.SetOrgShape(tile, tile, K);
    mm.SetShape(tile, tile, K);
    mm.SetBufferSpace(-1, -1, -1);
    mm.SetFixSplit(tile, tile, 64);
    AscendC::tiling::TCubeTiling t;
    const int64_t rc = mm.GetTiling(t);
    TORCH_CHECK(rc != -1, "matmul ubc tiling computation failed");
    const size_t bytes = sizeof(AscendC::tiling::TCubeTiling);
    TORCH_CHECK(bytes <= 256, "TCubeTiling larger than 256B");
    std::vector<uint8_t> host(256, 0);
    std::memcpy(host.data(), &t, bytes);
    auto cpu = at::from_blob(host.data(), {256}, at::TensorOptions().dtype(at::kByte)).clone();
    auto dev = at::empty({256}, options.dtype(at::kByte));
    dev.copy_(cpu);
    return dev;
}

auto launch_linear = [&](const at::Tensor &src, const at::Tensor &wt, const at::Tensor &bias,
                         at::Tensor &dst, int64_t M, int64_t N, int64_t K) {
    constexpr int64_t kTile = 128;
    const int64_t tilesM = (M + kTile - 1) / kTile;
    const int64_t tilesN = (N + kTile - 1) / kTile;
    const int64_t nTasks = tilesM * tilesN;
    uint32_t bd = static_cast<uint32_t>(std::min<int64_t>(cores, std::max<int64_t>(1, nTasks)));
    const auto &til = get_tiling_ubc(x, K, kTile);
    void *tP = til.data_ptr();
    void *wP = wt.data_ptr();
    void *bP = bias.data_ptr();
    void *xP = src.data_ptr();
    void *yP = dst.data_ptr();
    int64_t hb = 1;
    int64_t Mv = M, Nv = N, Kv = K, mtv = kTile;
    EXEC_KERNEL_CMD(ol_linear, bd, xP, wP, bP, yP, tP, Mv, Nv, Kv, mtv, hb);
};
```

## 系统信息

- 工具链/平台：CANN 9.0.0，Ascend310P3（dav-m200），`__NPU_ARCH__==2002`，device 5。
- 文件：`op_kernel/outlook_attention.cpp`（`StoreTileF32`、`OlLinear`、`MmCub`）、`op_host/outlook_attention.cpp`（`make_tiling_ubc`/`get_tiling_ubc`/`launch_linear`）。
- 移植来源（本地来源，未固定 revision）：同平台 47_DoubleAttention 的 `perf/47_DoubleAttention/opt_iter_14/NOTES.md` 记录 “VECALC-C NZ variants are NOT usable when orgN != tile: the library writes the UB acc tile with row stride = runtime orgN (CopyCubeOutFixpipe::GetDstStride -> GetOrgWidth -> GetOrgN)”。

## 验证信号

以下信号来自 55_OutlookAttention 在 310P 上的 A5 构建：C-in-UB 配方（kernel/host 与来源配方逐行对齐）在真实形状上跑 4-case sanity 与 identity 布局探针，并记录 tiling。

- 4-case sanity `matched=0.0060–0.0173`、`MERE≈9`、`maxabs 5.5–55.4`（来源平台：310p；证据等级：tool_observed）。
- identity 探针解码：每个 128 行 tile 的第 0–1 行正确，每个 128 列 tile 的局部 64–79 列（16 列 stripe）严重错，错误段不匹配其它行/列块（来源平台：310p；证据等级：tool_observed）。
- tiling 打印为 `usedCore=1 M=128 N=128 … baseM=128 baseN=128 baseK=128 … transLen=135168`，与来源算子的 probe 字段一致（来源平台：310p；证据等级：tool_observed）。
- 合成 shape 上确定性触发 `507015 aicore exception — The DDR address of the MTE instruction is out of range`，fault kernel 为 `ol_linear`（来源平台：310p；证据等级：tool_observed）。

增量（N 对齐 / tiling-K 契约）：
- N 对齐：`M=25 N=96 K=64` → `maxabs 7.629e-06 OK`；`M=32 N=81 K=64` → `maxabs 4.736e+01 BAD`；`M=25 N=81 K=64` → `maxabs 3.821e+01 BAD`（来源平台：310p；证据等级：tool_observed）。
- K 与 tiling：固定 64×64×64 tiling 时 `64 64 128`/`64 64 256` 无输出/EOF；按真实 K 生成后 `64 64 128` → `maxabs 1.526e-05 OK`，`64 64 192` → `2.289e-05 OK`，`64 64 256` → `3.052e-05 OK`，`128 64 512` → `6.866e-05 OK`（来源平台：310p；证据等级：tool_observed）。
- GM 操作数：`64 64 64` → `1.907e-06 OK`，`64 64 512` → `2.289e-05 OK`，`128 64 2048` → `7.629e-05 OK`（来源平台：310p；证据等级：tool_observed）。
- 转置 B：`M=16 N=16 K=16` → `maxabs 9.537e-07 OK`，`64 64 64` → `5.722e-06 OK`，`128 256 64` → `9.537e-06 OK`；N=81 的转置 B 同样错（`3.821e+01`）（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 Ascend310P3 + CANN 9.0.0 上验证；其它平台的 C UB 布局约定未验证。
- `orgN == tile` 时该配方可能正确（来源算子的部分生产路径如此）；本算子的大 N projection（orgN 448/784/96 等）不满足该前提。
- 另有一个独立的失败模式：合成 shape 上的 MTE DDR OOB，说明即使布局对齐，该移植在本算子的缓冲区/tiling 组合下也不安全；本卡不把它归因到 orgN。
- 未决项（优先）：在库源码中确认 `CopyCubeOutFixpipe::GetDstStride` 的实现与 orgN 的取值点；并验证“把 orgN 也设成 tile 并分块调用”能否让该配方在 310P 上安全成立（本 trace 未尝试）。
- 上述 GM-NN 负结果卡的当前落库位置：[MatmulImpl transB=0 预转置 B 路径输出全错](../runtime/matmulimpl_transb0_pretransposed_b_failure.md)（batch3 互链补充）。

## 增量契约一：N 必须 16 对齐，C 按 [mPad,nPad] base tile 写出

### 现象

在 310P 上用 `mm_probe` 测 MatmulImpl（`TPosition::VECCALC`、`CubeFormat::ND`、fp16 A/B、fp32 C）的形状包络，输入 A 是 UB 内行主序 `[M,K]`，B 是 `[K,N]`（NN）或 `[N,K]`（NT，转置 B），C 是 UB 内 `[M,N]` fp32。N 对齐相关结果：

- `M=25 N=96 K=64` → `maxabs 7.629e-06 OK`；
- `M=32 N=81 K=64` → `maxabs 4.736e+01 BAD`；
- `M=25 N=81 K=64` → `maxabs 3.821e+01 BAD`；
- N=81 的转置 B 同样错（`3.821e+01`），与 NN 的 N 对齐规则一致。

### 根因

cube 的 C 结果按 16×16 的 base tile 写回 UB。N=81 时实际写出的是 `[ceil(M/16)*16, ceil(81/16)*16] = [mPad, 96]` 的 tile 布局；调用方按 `[M, 81]` 行主序去读，列偏移就错了，表现为大面积错误。M 任意没有问题，因为 C 按 `[mPad, nPad]` 布局时只影响行数，调用方读前 M 行仍然对；N 是决定列跨度的那个维度。

### 解决配方

调用方在 host 侧把 N 补到 16 的倍数（补零列），kernel 内按 `nPad` 读 C 的前 N 列；不要按 `[M, N]` 行主序去读一个 N 非 16 倍数的 cube 输出。

```cpp
mm.SetOrgShape(M, N, K);
mm.SetShape(M, N, K);
mm.SetFixSplit(std::min<int64_t>(64, M), std::min<int64_t>(64, N), std::min<int64_t>(64, K));
```

## 增量契约二：MatmulApiTiling 必须按本次真实 K 生成

### 现象

同一探针中：

- `64 64 128` / `64 64 192` / `64 64 256` / `128 64 512`：host 仍用“为 64×64×64 生成的 tiling”时，前几组表现为挂死/EOF，被误读成“K>64 不支持”；
- 把 host 的 tiling 改成按真实 `(M,N,K)` 生成后，`64 64 128`、`64 64 192`、`64 64 256`、`128 64 512` 全部通过（`maxabs 1.5e-5 ~ 6.9e-5`）；
- GM 操作数的 MatmulImpl：`64 64 64`、`64 64 512`、`128 64 2048` 全部通过（`maxabs 1.9e-6 ~ 7.6e-5`）。

也就是说 K 本身没有 64 的上限；“K>64 挂死”是 tiling 与真实 K 不一致导致的。

### 根因

`MatmulApiTiling` 生成的 `baseK/singleCoreK/depthA1/depthB1` 等字段是按构造时的 K 算的。host 用 K=64 的 tiling，kernel 却 `SetOrgShape(..., K=128/256)`，cube 按 64 的 K 步长/深度去寻址，导致挂死或 EOF。把 tiling 改成按真实 K 生成后，K=512（VECCALC）和 K=2048（GM）都能正常工作。

### 解决配方

host：tiling 缓存键必须包含真实 `(device, M, N, K, transB)`，不能只按 device 缓存一套 64×64×64：

```cpp
// tiling cache keyed by (device, M, N, K, transB)
const at::Tensor &get_tiling(const at::Tensor &ref, int64_t M, int64_t N, int64_t K, int64_t transB)
{
    static std::mutex mtx;
    static std::map<std::tuple<int, int64_t, int64_t, int64_t, int64_t>, at::Tensor> cache;
    const auto key = std::make_tuple(ref.get_device(), M, N, K, transB);
    std::lock_guard<std::mutex> lock(mtx);
    auto it = cache.find(key);
    if (it == cache.end()) {
        it = cache.emplace(key, make_tiling(ref.options(), transB, M, N, K)).first;
    }
    return it->second;
}
```

`make_tiling` 里用真实形状：

```cpp
mm.SetOrgShape(M, N, K);
mm.SetShape(M, N, K);
mm.SetFixSplit(std::min<int64_t>(64, M), std::min<int64_t>(64, N), std::min<int64_t>(64, K));
```

kernel：每次调用用真实形状设置 org/single：

```cpp
mm_.SetOrgShape(static_cast<int32_t>(mcur), static_cast<int32_t>(N_), static_cast<int32_t>(K_));
mm_.SetSingleShape(static_cast<int32_t>(mcur), static_cast<int32_t>(N_), static_cast<int32_t>(K_));
mm_.SetTensorA(aUb_, false);
mm_.SetTensorB(bUb_, false);
mm_.IterateAll(cUb_);
```

### 设计决策

- 选择“按真实 K 生成 tiling + 缓存”而不是“固定 K=64 分块累加”：单次全 K 的 L0C 累加顺序与 vendor Linear 一致，能拿到逐位一致（见 [310P fp32 matmul 逐位复现卡](../precision/310p_fp32_matmul_fp16_internal_bare_mmad_bit_exact.md)）；分块累加会在 UB 里再做一次加法，顺序不同。
- 选择 host 侧补零 N 而不是 kernel 内动态处理尾列：补零后 C 的 `[mPad,nPad]` 布局与读取布局一致，且 MatmulImpl 的 C 写出逻辑不需要改。
- 没有使用 `SetTail`：本 trace 的验证表明 `SetSingleShape(mcur,N,K)` 已足够；`SetTail` 在 m200 的行为未验证。

### 契约关系：与基稿 orgN 配方、GM-NN 负结果三者独立

- 基稿的“C 的 UB acc 行 stride 取运行时 orgN”与本节两个契约是**三个独立契约**：N 16 对齐决定 C 的列跨度；tiling-K 决定 cube 的 K 寻址；orgN 决定 UB 行 stride。前两者成立不推出基稿配方在 `orgN != tile` 时可移植。
- N 16 对齐只适用于 VECCALC/ND 路径；GM 路径的 NN（非转置 B）另有 orgN/行距限制：本 trace 中 GM-NN 的 N>64 仍失败，见 [MatmulImpl transB=0 预转置 B 路径输出全错卡](../runtime/matmulimpl_transb0_pretransposed_b_failure.md)。不得把本卡的 N 规则直接套到 GM-NN，也不得据此宣称 GM-fed NN 通用可用。

## 坏实践

- 把“另一个算子 49/50 通过的配方”直接逐行移植到 orgN 不同的算子；配方隐含 `orgN == tile` 的前提，不读来源 NOTES 会踩。
- 用 `StoreTileF32(srcPitch=NT)` 解析 UB，却不核对运行时 orgN。
- 看到“第 0–1 行正确、部分 16 列 stripe 错”就归因到 DataCopy 的 512B blockLen/burst；本 trace 的 shift 探针已排除“数据来自别的行/列块”，这是行 stride 错位而不是搬运截断。

## 误诊

- 曾把该错位归因于 `transLength=135168` 超过 32KB workspace，认为 API 的 ND2NZ 暂存越界写坏了 acc；后续 A3 的打印与来源配方 NOTES 表明 workspace 不是主因，真正依赖是 `GetDstStride = runtime orgN`。该误诊消耗了一轮诊断。
