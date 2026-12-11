---
type: "Runbook"
title: "每核一次 IterateAll 的 host 分块多核 linear"
description: "把 M 方向切片按核数分块、每次 launch 每核只做一次 IterateAll，既避开多 tile 复用又摊销 launch 开销；310P 上 C1 路线相对入口约 1.61×。"
tags: [task.optimization, topic.performance.optimization.optimization_overview, topic.implementation.kernel_launch, topic.implementation.api_layer.high_level_api]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: ["310p"]
---

# 每核一次 IterateAll 的 host 分块多核 linear

## 现象

在 55_OutlookAttention 的 310P（dav-m200，CANN 9.0.0）优化中，入口基线的 12-case 路线明显低于目标（只有 11/12 valid）。linear 是主要耗时：当时每个 128 行切片一次 kernel launch、`bd=1`（单核），launch/tiling/Init 开销与 8 核算力都没被利用。直接改成“单次 launch、每核循环多个 tile”会破坏精度（见“同一 MatmulImpl 每核多次 IterateAll 致系统性错”卡），于是采用中间方案：

- host 侧仍按 128 行切片（`kSlice=128`）；
- 每 `kChunk=8` 个切片组成一次 launch；
- 这次 launch 的 `bd = min(cores, ntiles)`，kernel 内每个核恰好处理一个切片的 `IterateAll`；
- 通过多次 launch（每 8 个切片一次）来覆盖整个 M，避免任何核在同一个 launch 内二次进入 `IterateAll`。

该方案用约 8 倍的 launch 合并把每个 tile 的固定开销摊薄，同时保持“每核一次 IterateAll”的安全前提。C1 构建（scatter gather + chunked 多核 linear + pool_h/fold half + 物化消除）的 13-case stress 为 11/13（仅 fp32 边际两例）；12-case 路线相对入口基线约 **1.61×**（同平台、同一 12-case；路线级对比，包含同轮的 gather/物化改动；见性能影响与失效边界）。

## 适用场景

- 工程形态：kernel 直调 + MatmulImpl GM ND 操作数；host 侧按 M 方向调度。
- API 路径：`EXEC_KERNEL_CMD(ol_linear, bd, ...)`、`MatmulImpl::SetOrgShape/SetSingleShape/SetTensorA/SetTensorB/IterateAll`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`operator_family`（310P 上用 MatmulImpl GM-ND C 且 M 较大的 projection/GEMM）。
- 路线优先级：`recommended_fastpath`（在“每核一次 IterateAll”的安全约束下最大化多核摊销）。
- 明确不适用/未验证：M 很小的场景（tilesM < 核数）分块无收益，chunk 退化为一次多核 launch；其它平台未验证。

## 解决配方

Before（每 128 行一次单核 launch，bd=1）：

```cpp
// op_host/outlook_attention.cpp（C1 之前）
// exactly ONE IterateAll per launch (an inner per-tile loop reusing the
// matmul workspace races); the M tiling is therefore done on the host.
constexpr int64_t kSlice = 128;
const auto &til = get_tiling(x, kSlice, N, K, 1, true);
void *tP = til.data_ptr();
void *wP = wt.data_ptr();
void *bP = bias.data_ptr();
uint32_t bd = 1;
int64_t hb = 1;
for (int64_t m0 = 0; m0 < M; m0 += kSlice) {
    const int64_t mcur = std::min<int64_t>(kSlice, M - m0);
    void *xP = static_cast<char *>(src.data_ptr()) + m0 * K * 2;
    void *yP = static_cast<char *>(dst.data_ptr()) + m0 * N * 4;
    int64_t Mv = mcur, Nv = N, Kv = K, mtv = mcur;
    EXEC_KERNEL_CMD(ol_linear, bd, xP, wP, bP, yP, tP, Mv, Nv, Kv, mtv, hb);
}
```

After（按核数分块，每核每次 launch 一次 IterateAll）：

```cpp
// op_host/outlook_attention.cpp（C1）
// Multi-core, but EXACTLY ONE IterateAll per core per launch (at most
// kChunk = cores M-tiles per launch), so no block re-enters IterateAll
// with a dirty matmul workspace.  transB=1 (the validated GM path).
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
```

kernel 侧保持每个 block 只处理一个 task 的循环（`for (task = GetBlockIdx(); task < tilesM; task += GetBlockNum())`，在此 launch 内 tilesM == ntiles ≤ 8，因此每核最多一次）。

## 设计决策

1. **为什么不是一次 launch + 每核多 tile**：那样会触发 MatmulImpl 在单 launch 内多次 IterateAll 的系统性错误（见 [负结果卡](matmulimpl_multi_iterateall_per_core_systematic_error.md)）；`PIPE_ALL` 不足以修复。
2. **为什么 kChunk=8**：310P 的 AIV 核数在本环境为 8；`bd=min(cores, ntiles)` 让每个核恰好一个 tile，同时保留小 M 时按实际 tile 数缩核。
3. **为什么 kSlice=128**：与 MatmulImpl 的常规 baseM 对齐；`mtv` 用 kSlice 而不是整个 chunk，保证每次 IterateAll 的形状固定。
4. **chunk 边界用 host 循环**：把“多 tile”分到多次 launch，用 kernel 边界保证 MatmulImpl 的状态在跨 tile 时被重新初始化。

## 系统信息

- 工具链/平台：CANN 9.0.0，Ascend310P3（dav-m200），`__NPU_ARCH__==2002`，device 5，`core_num()` 读 `PlatformAscendCManager` 的 `GetCoreNumAiv()`（本环境 8）。
- 文件：`op_host/outlook_attention.cpp` 的 `launch_linear`；`op_kernel/outlook_attention.cpp` 的 `OlLinear::Process`。
- 验证脚本：`scripts/check55.py`（13-case stress / 50-case 全量）、`ops/ops-profiling/scripts/msprof_profile_run.sh --quick`（12-case perf）。

## 性能影响

同一算子、同一 12-case 固定集、同一 310P：

- C1（chunked 多核 + scatter gather + 物化消除）相对入口基线路线的 geomean 约 **1.61×**（同一 12-case、同一平台；路线级）。
- 分 case 的路线对比（C1 / 入口）：case0 约 1.70×、case9 约 2.20×、case10 约 1.70×、case11 约 2.43×（均为同一 12-case、同一平台；入口基线为单核 bd=1 路线）。
- 注意：C1 路线同时包含 scatter gather 与物化消除，上述倍数不能全部归因于 chunked 调度；本卡只声称“该调度在保持精度的前提下参与实现了这一路线级提升”。

## 验证信号

以下信号来自 55_OutlookAttention 在 310P/device 5 上的 C1 构建：chunked 多核 linear（每核一次 IterateAll）+ scatter gather + 物化消除，跑 13-case stress 与 12-case perf。

- 13-case stress `SUMMARY 11/13 PASS`（仅 fp32 边际两例失败），说明多核 chunked 调度未引入新的系统性错误（来源平台：310p；证据等级：tool_observed）。
- 12-case 路线相对入口基线约 1.61×（11/12 valid；同平台、同一 12-case）（来源平台：310p；证据等级：tool_observed）。
- 构建产物 binary `7e960e94f99187cd8771f394962b19b87afd92bb4d3c40150074f7fda403f324`（来源平台：310p；证据等级：artifact_verified）。

## 失效边界

- 只在 Ascend310P3 + CANN 9.0.0 验证；其它平台的核数/launch 开销不同，kChunk 的最优值需重测。
- 小 M（tilesM ≤ 核数）时 chunk 退化为一次多核 launch，收益有限；极小 case 的 launch 开销仍占主导。
- 该调度只解决“摊销 launch 开销”，不解决 MatmulImpl GM-ND C 的 sporadic 整片损坏（那是另一条数据通路问题，最终由 C-in-GM NZ 修复）。
- 未决项：在 transB=1 路径上，chunk 大小 8/16/32 与 `bd` 的交互未系统扫描；大 M 时 chunk 的尾块（ntiles < 8）效率未优化。

## 坏实践

- 为了进一步省 launch，把 chunk 合到一次大 launch 并让每核循环多个 tile；会回到系统性错误。
- 把 C1 的 1.61× 全部算到多核调度头上；同轮还有 scatter gather/物化消除的贡献。
- 用极小的 sanity 集验收调度改动；必须包含大 C/大 M 的 case。
