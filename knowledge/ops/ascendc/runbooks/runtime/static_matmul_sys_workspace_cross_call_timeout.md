---
type: "Runbook"
title: 静态sys-workspace缓存致间歇超时
description: 隔离调用通过而连续电池出现aicore timeout；跨调用静态Matmul工作区需改每次新建。
tags: [task.debugging, topic.memory, topic.programming_model.execution_unit.cube]
status: stable
sources: []
created_at: '2026-11-18T15:10:34Z'
updated_at: '2026-11-18T15:10:34Z'
platforms: [310p]
---

# 静态sys-workspace缓存致间歇超时

## 适用场景
- 工程形态：torch-extension 连续多次调用含 Matmul sys-workspace 的 kernel。
- API 路径：host 静态 `at::Tensor` workspace 缓存、`SetSysWorkspace`、隔离/连续 A/B。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200 / NpuArch 2002），CANN 9.0.0；frontmatter 仅登记 `310p`。
- 适用粒度：`operator_family`。
- 路线优先级：`recommended_fastpath`。
- 明确不适用 / 未验证场景：只读且协议明确允许复用的 workspace 不在结论内；不同框架版本未验证。

## 现象
N-mode 修复后，单个形状隔离调用可以通过，但连续精度电池在若干调用后出现真实 `aicore timeout`。同一形状单独重跑又能通过，呈现“隔离过、连跑挂”的状态依赖签名。

## 判别方法
对 host 的 workspace 生命周期做单变量 A/B：保持 kernel 和输入不变，只把静态缓存的 sys-workspace 改为每次调用新建。终版 host 函数保留 `at::empty` 的每调用分配，完整函数见下。

```cpp
std::tuple<at::Tensor, at::Tensor, at::Tensor> lstm_310p(
    const at::Tensor &x, const at::Tensor &weight_ih_l0, const at::Tensor &weight_hh_l0,
    const c10::optional<at::Tensor> &bias_ih_l0, const c10::optional<at::Tensor> &bias_hh_l0,
    const at::Tensor &h_0, const at::Tensor &c_0, bool batch_first)
{
    // ---- shape / dtype / surface validation (fail-loud) ----
    TORCH_CHECK(x.dim() == 3, "lstm_310p: x must be 3-D (S,B,I) or (B,S,I)");
    const auto dt = x.scalar_type();
    const bool isFp16 = (dt == at::kHalf);
    TORCH_CHECK(isFp16 || dt == at::kFloat, "lstm_310p: dtype scope = fp16/fp32 (310P has no bf16/fp64)");
    TORCH_CHECK(x.device().type() == c10::DeviceType::PrivateUse1, "lstm_310p: x must be an NPU tensor");
    TORCH_CHECK(weight_ih_l0.scalar_type() == dt && weight_hh_l0.scalar_type() == dt &&
                    h_0.scalar_type() == dt && c_0.scalar_type() == dt,
                "lstm_310p: all tensor inputs must share x's dtype");
    TORCH_CHECK(weight_ih_l0.dim() == 2 && weight_hh_l0.dim() == 2,
                "lstm_310p: weights must be 2-D [4H,I]/[4H,H]");
    TORCH_CHECK(h_0.dim() == 3 && h_0.size(0) == 1, "lstm_310p: single-layer only (h_0 = [1,B,H])");
    TORCH_CHECK(c_0.sizes() == h_0.sizes(), "lstm_310p: c_0 must match h_0");

    const int64_t S = batch_first ? x.size(1) : x.size(0);
    const int64_t B = batch_first ? x.size(0) : x.size(1);
    const int64_t I = x.size(2);
    const int64_t H = weight_hh_l0.size(1);
    TORCH_CHECK(weight_ih_l0.size(0) == 4 * H && weight_ih_l0.size(1) == I,
                "lstm_310p: weight_ih must be [4H,I] with H from weight_hh");
    TORCH_CHECK(h_0.size(1) == B && h_0.size(2) == H, "lstm_310p: h_0 must be [1,B,H] matching x");
    TORCH_CHECK(S > 0 && B > 0 && H > 0 && I > 0, "lstm_310p: empty tensors not supported");
    TORCH_CHECK(H % 32 == 0 && (H % 64 == 0 || H == 32),
                "lstm_310p: H must be a 32-multiple and either 32 or a 64-multiple (alignment contract)");

    const bool hasBias = bias_ih_l0.has_value() && bias_hh_l0.has_value();
    if (hasBias) {
        TORCH_CHECK((*bias_ih_l0).dim() == 1 && (*bias_ih_l0).size(0) == 4 * H &&
                        (*bias_hh_l0).size(0) == 4 * H,
                    "lstm_310p: biases must be [4H]");
        TORCH_CHECK((*bias_ih_l0).scalar_type() == dt && (*bias_hh_l0).scalar_type() == dt,
                    "lstm_310p: bias dtype must match x");
    }

    const int64_t kChunk1 = E4SafeChunk(I);
    const int64_t kChunk2 = E4SafeChunk(H);

    // ---- platform facts (runtime query; never a hardcoded core count) ----
    auto *platform = platform_ascendc::PlatformAscendCManager::GetInstance();
    TORCH_CHECK(platform != nullptr, "lstm_310p: platform_ascendc manager init failed");
    const int64_t coreNum = static_cast<int64_t>(platform->GetCoreNumAiv());
    TORCH_CHECK(coreNum > 0, "lstm_310p: GetCoreNumAiv query failed");

    // ---- work split ----
    const int64_t rowsTotal = S * B;
    const int64_t sbp = (rowsTotal + A20_MTILE - 1) / A20_MTILE * A20_MTILE;
    const int64_t bp = (B + A20_MTILE - 1) / A20_MTILE * A20_MTILE;
    const int64_t mTiles1 = sbp / A20_MTILE;
    const int64_t nTiles1 = (4 * H + A20_NTILE1 - 1) / A20_NTILE1;
    const int64_t tasks1 = mTiles1 * nTiles1;
    const int64_t mTiles2 = bp / A20_MTILE;
    // Constraint-1: fill available cores; small-shape exemption min(tasks, cores)
    int64_t usedCores = std::min<int64_t>(coreNum, std::max<int64_t>(std::max(tasks1, mTiles2), 1));
    bool nMode = (mTiles2 <= 2) && (H >= 32);
    int64_t nSplit = 1;
    if (nMode) {
        // lane slices: power of two, each <= H/16 lanes; nDim = 4*H/nSplit <= 256
        // (UB C-tile cap) forces nSplit >= ceil(H/64)
        int64_t ns = std::min<int64_t>(8, H / 16);
        const int64_t nsMin = (4 * H + 255) / 256;
        ns = std::max<int64_t>(ns, nsMin);
        while (ns > 1 && ((H % ns) != 0 || (ns & (ns - 1)) != 0)) {
            --ns;
        }
        nSplit = ns;
        if (nSplit < 2) {
            nMode = false;  // no parallelism to gain
        } else {
            // blockDim MUST equal nSplit: phantom cores (blk >= nSplit) have no
            // lane slice and would read W rows past 4H / write lanes past H
            usedCores = nSplit;
        }
    }
    const int64_t base1 = tasks1 / usedCores;
    const int64_t rem1 = tasks1 % usedCores;
    const int64_t base2 = mTiles2 / usedCores;
    const int64_t rem2 = mTiles2 % usedCores;
    const int64_t nchB = (H % 64 == 0) ? 64 : 32;  // B-mode lane chunk width
    // N-split mode: phase 2 partitions LANES across cores when the batch axis
    // cannot fill them (mTiles2 <= 2). Each core owns lanes [k*ln, (k+1)*ln)
    // for ALL FOUR gates (W rows contiguous via the slice-major permutation),
    // with its W slice resident in L1 across the whole t loop.
    const int64_t nch = nMode ? (H / nSplit) : nchB;   // per-core lane width (N mode)
    const int64_t ngrp = nMode ? 1 : H / nchB;         // hci groups (B mode)
    const int64_t nDim = 4 * nch;                      // phase-2 GEMM N


    // ---- tiling payload (host mirror of the kernel struct) ----
    Lstm310pTilingData td;
    std::memset(&td, 0, sizeof(td));
    td.S = static_cast<uint64_t>(S);
    td.B = static_cast<uint64_t>(B);
    td.H = static_cast<uint64_t>(H);
    td.I = static_cast<uint64_t>(I);
    td.nch = static_cast<uint32_t>(nch);
    td.ngrp = static_cast<uint32_t>(ngrp);
    td.nq = static_cast<uint32_t>(nch / 16);  // fractals per gate chunk (MUST be set — struct default 0)
    td.kChunk1 = static_cast<uint32_t>(kChunk1);
    td.kChunk2 = static_cast<uint32_t>(kChunk2);
    td.mTiles1 = static_cast<uint64_t>(mTiles1);
    td.tasks1 = static_cast<uint64_t>(tasks1);
    td.usedCores = static_cast<uint64_t>(usedCores);
    td.formerCores = static_cast<uint64_t>(rem1);
    td.formerTasks = static_cast<uint64_t>(base1 + 1);
    td.tailTasks = static_cast<uint64_t>(base1);
    td.mTiles2 = static_cast<uint64_t>(mTiles2);
    td.mTiles2N = static_cast<uint64_t>(mTiles2);  // N-mode: every core sweeps all
    td.formerCores2 = static_cast<uint64_t>(rem2);
    td.formerTasks2 = static_cast<uint64_t>(base2 + 1);
    td.tailTasks2 = static_cast<uint64_t>(base2);
    td.isFp16Out = isFp16 ? 1 : 0;
    td.nMode = nMode ? 1 : 0;

    // ---- matmul tilings (TSCM/NZ fp16 operands, fp32 C into UB) ----
    {
        uint64_t l1Size = 0;
        uint64_t l0CSize = 0;
        platform->GetCoreMemSize(platform_ascendc::CoreMemType::L1, l1Size);
        platform->GetCoreMemSize(platform_ascendc::CoreMemType::L0_C, l0CSize);

        auto makeTiling = [&](TCubeTiling &out, int64_t n, int64_t kChunk) {
            matmul_tiling::MatmulApiTiling mmApi(*platform);
            mmApi.SetAType(matmul_tiling::TPosition::TSCM, matmul_tiling::CubeFormat::NZ,
                           matmul_tiling::DataType::DT_FLOAT16, false);
            mmApi.SetBType(matmul_tiling::TPosition::TSCM, matmul_tiling::CubeFormat::NZ,
                           matmul_tiling::DataType::DT_FLOAT16, true);
            mmApi.SetCType(matmul_tiling::TPosition::VECCALC, matmul_tiling::CubeFormat::NZ,
                           matmul_tiling::DataType::DT_FLOAT);
            mmApi.SetShape(static_cast<int32_t>(A20_MTILE), static_cast<int32_t>(n),
                           static_cast<int32_t>(kChunk));
            mmApi.SetOrgShape(static_cast<int32_t>(A20_MTILE), static_cast<int32_t>(n),
                              static_cast<int32_t>(kChunk));
            mmApi.SetBufferSpace(static_cast<int32_t>(l1Size / 2), static_cast<int32_t>(l0CSize));
            TORCH_CHECK(mmApi.GetTiling(out) != -1, "lstm_310p: MatmulApiTiling GetTiling failed");
        };
        makeTiling(td.mm1, A20_NTILE1, kChunk1);
        makeTiling(td.mm2, 64, kChunk2);  // N=64 per-block GEMMs (conv-proven shape)
    }

    // ---- tiling -> GM buffer (kernel E5 channel; shape-keyed cache) ----
    std::ostringstream ks;
    ks << S << "_" << B << "_" << H << "_" << I << "_" << (isFp16 ? 1 : 0) << "_" << kChunk1 << "_"
       << kChunk2 << "_" << usedCores << "_" << (nMode ? nSplit : 0);
    at::Tensor tilingBuf;
    {
        std::lock_guard<std::mutex> lk(gTilingCacheMu);
        auto it = gTilingCache.find(ks.str());
        if (it != gTilingCache.end()) {
            tilingBuf = it->second;
        } else {
            at::Tensor tilingCpu = at::empty({A20_TILING_BUF_BYTES}, at::TensorOptions().dtype(at::kByte));
            std::memcpy(tilingCpu.data_ptr(), &td, sizeof(td));
            tilingBuf = at::empty({A20_TILING_BUF_BYTES}, x.options().dtype(at::kByte));
            tilingBuf.copy_(tilingCpu);
            gTilingCache.emplace(ks.str(), tilingBuf);
        }
    }

    // ---- GM operand staging ----
    const auto halfOpt = x.options().dtype(at::kHalf);
    const auto f32Opt = x.options().dtype(at::kFloat);

    // x16 [sbp, I]: fp16 staging (route-1 quantization for fp32 cases), tail zero-pad
    at::Tensor xSeq = batch_first ? x.transpose(0, 1).contiguous() : x.contiguous();
    at::Tensor x16 = at::zeros({sbp, I}, halfOpt);
    x16.slice(0, 0, rowsTotal).copy_(xSeq.reshape({rowsTotal, I}));

    // weights, row-permuted hci-major: [4, ngrp, nch, K] -> [ngrp, 4, nch, K] -> [4H, K]
    // split-major permutation: B-mode (hci, gate, lane) == N-mode (core, gate, lane)
    const int64_t permSplit = nMode ? nSplit : ngrp;
    auto permRows = [](const at::Tensor &w, int64_t split, int64_t laneW, int64_t K, bool toHalf) {
        at::Tensor t = w.reshape({4, split, laneW, K}).permute({1, 0, 2, 3}).reshape({4 * laneW * split, K});
        return toHalf ? t.to(at::kHalf) : t;
    };
    // (ptr-keyed staging caches RETIRED: the torch caching allocator recycles
    //  data_ptrs across calls with different content — case-22 poisoning evidence)
    at::Tensor wih4 = permRows(weight_ih_l0, permSplit, nch, I, !isFp16);
    at::Tensor whh4 = permRows(weight_hh_l0, permSplit, nch, H, !isFp16);

    // bias fp32 (exact ref semantics: fp32 add of the two biases), permuted cols,
    // then baked into a [4H/16, 64, 16] broadcast tile for the phase-1 fold
    at::Tensor bias4;
    if (hasBias) {
        bias4 = bias_ih_l0->to(at::kFloat) + bias_hh_l0->to(at::kFloat);
    } else {
        bias4 = at::zeros({4 * H}, f32Opt);
    }
    const int64_t fract = 4 * H / 16;
    bias4 = bias4.reshape({4, permSplit, nch}).permute({1, 0, 2}).reshape({4 * H}).contiguous();
    at::Tensor biasBc = bias4.reshape({fract, 1, 16}).expand({fract, 64, 16}).contiguous();

    // state workspaces (padded to 64-row multiples; pad rows stay zero)
    at::Tensor h16ws = at::zeros({2, bp, H}, halfOpt);  // double-buffered h operand
    h16ws.select(0, 0).slice(0, 0, B).copy_(h_0.select(0, 0));
    at::Tensor cws = at::zeros({bp, H}, f32Opt);
    cws.slice(0, 0, B).copy_(c_0.select(0, 0).to(at::kFloat));

    // outputs (fully written by the kernel for every real row)
    at::Tensor y = at::empty({rowsTotal, H}, x.options());
    at::Tensor hn = at::empty({1, B, H}, x.options());
    at::Tensor cn = at::empty({1, B, H}, x.options());

    at::Tensor gatesx = at::empty({rowsTotal, 4 * H}, f32Opt);
    // fresh per call (static cache's cross-call sys-ws state hung); the 24MB matmul
    // scratch needs no zeroing — only the warmup source + barrier flags do
    at::Tensor ws = at::empty({static_cast<int64_t>(A20_SYS_WS + A20_CARVE_WS + 2048)},
                              x.options().dtype(at::kByte));

    ws.slice(0, static_cast<int64_t>(A20_SYS_WS + A20_CARVE_WS),
             static_cast<int64_t>(A20_SYS_WS + A20_CARVE_WS + 2048)).zero_();  // warm+flags
    aclrtSynchronizeStream(c10_npu::getCurrentNPUStream().stream(false)); // PB-106

    const uint32_t blockDimV = static_cast<uint32_t>(usedCores);
    EXEC_KERNEL_CMD(lstm_310p, blockDimV, x16, wih4, whh4, biasBc, h16ws, cws, gatesx, y, hn, cn, ws,
                    tilingBuf);

    at::Tensor out = y.view({S, B, H});
    if (batch_first) {
        out = out.transpose(0, 1);  // zero-copy view, same contract as the golden model
    }
    if (std::getenv("LSTM310P_DEBUG_BUFFERS") != nullptr) {
        // debug channel: expose the staged intermediates for path-level verification
        return {out, gatesx.clone(), at::cat({h16ws.to(at::kFloat).flatten(), cws.flatten()}, 0)};
    }
    return {out, hn, cn};
}
```

原始观测：静态缓存版本隔离通过、连跑超时；改为每调用新建后，连续 60 项电池完成且全部通过。

## 根因
静态缓存把 Matmul framework 的 sys-workspace 内部状态带到下一次独立调用，破坏每次 launch 所需的初始条件。它是跨调用生命周期问题，不同于单次调用内 SyncAll 旗标区重叠。

## 设计决策
每次调用创建新 workspace，同时只清零 warmup/旗标小窗口，避免把“禁止静态复用”误实现为“整块内存必须清零”。路线为 `recommended_fastpath`。

## 系统信息
CANN 9.0.0 / Ascend310P3；`lstm_310p_host.cpp` 中 ws 是局部 `at::Tensor`，不再使用静态 `gWsCache` 持有执行状态。

## 预防
- 对静态 device workspace 同时跑隔离与连续电池。
- 区分“分配器复用地址但内容重新初始化”与“跨调用保留框架状态”。
- 复查 sys-ws 是否由框架假设为零初始化或单次生命周期。

## 验证信号
来源为同一连续电池的静态缓存与每调用新建对照。
- 静态缓存版本出现 `rtDeviceSynchronizeWithTimeout ... aicore timeout`（来源平台：310p；证据等级：tool_observed）。
- 每调用新建后 60 项精度、确定性和非有限检查通过（来源平台：310p；证据等级：tool_observed）。

## 失效边界
未证明所有 workspace 都不能缓存；只有协议明确无状态且重建初始条件时才可另评。未决项：无。其他平台未验证，推断可迁移。

## 坏实践
为省一次分配把 Matmul sys-ws 设为进程级静态对象，再用单 case 通过证明其安全。

## 误诊
设备抖动一度掩盖了该状态依赖；同形状隔离/连跑 A/B 将环境问题与 workspace 生命周期分开。
