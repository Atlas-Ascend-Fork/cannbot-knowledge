---
type: "Runbook"
title: "prep kernel 合并 eager staging 并按形状路由"
description: "把 gather/cast/pad/transpose 的 5-7 个 eager 任务合并成单个 AscendC staging kernel，大任务形状回退 eager；配合误差逐位一致验证，prep 路线相对原 eager staging 路线整轮代表例几何平均约 1.21 倍（来源平台 310p）。"
tags: [task.optimization, topic.attention, topic.data_movement.layout_transform]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/data_layout_conversion/Transpose.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/type_conversion/Cast.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-07T15:49:00Z'
platforms: ["310p"]
---

# prep kernel 合并 eager staging 并按形状路由

## 现象

310P 纯 kernel 注意力（主核 Mmad 链已 50/50）整轮代表例几何平均低于参考实现（未达验收线）：每单元（unit, 64 列块）任务把 q/kv 行 gather、RN16 cast、零填 pad、V 转置分散在 5-7 个 eager 核上，f16 链（index_select+padQ+padK+transpose）与 f32 链（再加 2 cast+memset）各由多次固定开销主导小形状。需要一个不违反"host 仅 staging"铁律的压缩方案：**把整条 staging 串核内化为一个 prep kernel**，同时给大任务形状保留 eager 回退。

## 适用场景

- 工程形态：kernel 直调（torch-extension；host 只许 staging/cast/pad/launch，注意力数学必须在主核内）。
- API 路径：AscendC staging kernel（`DataCopy` 2D 行搬运、`gmIndices.GetValue` 逐行取 gather 行号、`Cast<half,float>` RNE、16×16 `Transpose`、`Duplicate` 零填、`V_MTE2/MTE2_V/V_MTE3/MTE3_V` 事件对）；host 分派 `env_int("OP73_PREP_MAX_TASKS", 32)`。
- 验证过的平台与 CANN 版本：Ascend 310P3（dav-m200），CANN 9.1.0。
- 适用粒度（transfer_scope）：`operator_family`（输入=原始 q/kv_cache/indices、内部需要 padded/转置布局的一切 decode/sparse 注意力内核）。
- 路线优先级：`recommended_fastpath`。
- 明确不适用/未验证：bf16 与非连续输入保留 eager（本卡形态未覆盖）；staging 已被上游融合的场景。

## 解决配方（设计要点）

1. **任务划分**：`(unit, 64 列块)` 二维任务，一个任务拥有其全部输出 tile（qPad/kPad/vT 对应块）→ 核间无 GM 写后读，免核间同步。
2. **零填先行 + 握手**：全 tile `Duplicate` 零 → `V_MTE2` 对 → 有效行 MTE2 装载（覆盖有效行，行尾保持零）→ `MTE2_V` 对 → `ToHalf` cast → `V_MTE3` 对 → GM 写出 → `MTE3_V` 对（下一任务复用 UB 前排空 GM 读者）。V 写与 MTE2 写必须握手（地址不重叠也不行，见判负卡）。
3. **gather**：行号逐个 `gmIndices.GetValue(unit*nk + j)` 取，K 行按 `DataCopyParams(1, blocks, 0, 0)` 单行搬。
4. **V 转置**：kHalf [128 键,64 D] 按 16×16 块 pack（`srcGap=(COLS-16)/16`，随列宽重算！）→ `Transpose` → scatter 回自然 [64 D,128 键]。
5. **host 按形状路由**：`estimatedPrepTasks = units * (Dp2 / 128)`，超过 `OP73_PREP_MAX_TASKS`（默认 32）的大 f16 形状走 legacy eager（实测 c33/c43 类 eager 更优）；f32 恒走 prep（64 列块）；`OP73_DISABLE_PREP`/`OP73_PREP_COLS` 提供独立回退开关。
6. **数值不变验证**：prep 版 50 例的 `max_abs_ours_vs_gold` 与基线**逐案完全相同**（误差值逐位一致），证明 staging 数值轨迹未变。

## 系统信息

- 工具链：CANN 9.1.0（tikcpp ascendc.cmake，SOC_VERSION=Ascend310P3），torch 2.10.0+cpu + torch_npu 2.10.0.post3。
- 目录布局：算子目录 `kernel/`（主核 + `op73_prep.cpp`）、`host/`（分派 + raw-launch）、`perf/`（model_new_ascendc.py 按 `__file__` 绝对锚定 .so、run_perf.sh）、`tests/`（run_precision.sh 逐例子进程）。
- 相关文件：`kernel/op73_prep.cpp`（本卡）、`host/op73_host.cpp`（路由）、`CMakeLists.txt`（多 kernel 目标）。
- 采集：msprof quick（kernel 级 Task_Duration，warmup=3，10 代表例）。

## 完整代码

基线 prep kernel（64 列块形态，verbatim 取自已验证的完整写入；完整版本在此基础上叠加：srcGap 参数化 `(COLS-16)/16`、整零块免握手+cast、f32 源缓冲常驻——三处均已在本组其他卡内联）：

```cpp
// ============================================================================
// op73 DenseSparseAttention P143 prep kernel (310P)
//
// Pure staging only: gather q/kv rows, RN16 cast, zero-pad Q/K, and transpose V.
// One (unit, 64-column) task owns all of its output tiles, so there is no GM
// write-after-read between cores. Attention mathematics remains in the main
// kernel. The eager staging path remains the fallback for bf16/unaligned input.
// ============================================================================
#include "kernel_operator.h"

using namespace AscendC;

namespace {

constexpr int32_t ROWS_Q = 64;
constexpr int32_t ROWS_K = 128;
constexpr int32_t COLS = 64;
constexpr int32_t Q_TILE = ROWS_Q * COLS;
constexpr int32_t K_TILE = ROWS_K * COLS;
constexpr int32_t VEC_CHUNK = 4096;
constexpr int32_t BLOCK16 = 16;
constexpr int32_t BLOCK16_ELEMS = BLOCK16 * BLOCK16;

template <typename T>
__aicore__ inline void ZeroTile(const LocalTensor<T>& dst, int32_t count) {
    for (int32_t off = 0; off < count; off += VEC_CHUNK) {
        const int32_t n = (count - off < VEC_CHUNK) ? count - off : VEC_CHUNK;
        Duplicate(dst[off], static_cast<T>(0.0f), n);
    }
}

template <typename T>
__aicore__ inline void ToHalf(const LocalTensor<half>& dst,
                              const LocalTensor<T>& src, int32_t count);

template <>
__aicore__ inline void ToHalf<half>(const LocalTensor<half>& dst,
                                    const LocalTensor<half>& src,
                                    int32_t count) {
    DataCopy(dst, src, DataCopyParams(count / BLOCK16, 1, 0, 0));
}

template <>
__aicore__ inline void ToHalf<float>(const LocalTensor<half>& dst,
                                     const LocalTensor<float>& src,
                                     int32_t count) {
    for (int32_t off = 0; off < count; off += VEC_CHUNK) {
        const int32_t n = (count - off < VEC_CHUNK) ? count - off : VEC_CHUNK;
        Cast<half, float>(dst[off], src[off], RoundMode::CAST_NONE, n);
    }
}

template <typename T>
__aicore__ void PrepRun(
    GM_ADDR q, GM_ADDR kv, GM_ADDR indices,
    GM_ADDR qPad, GM_ADDR kPad, GM_ADDR vT,
    int32_t nUnits, int32_t nh, int32_t nk, int32_t D, int32_t dp,
    int32_t hv, int32_t hvp,
    int64_t qElems, int64_t kvElems, int64_t indexElems,
    int64_t qPadElems, int64_t kPadElems, int64_t vTElems) {
    const int32_t core = GetBlockIdx();
    const int32_t nCores = GetBlockNum();
    const int32_t nD = dp / COLS;
    const int32_t tasks = nUnits * nD;

    GlobalTensor<T> gmQ, gmKV;
    GlobalTensor<int32_t> gmIndices;
    GlobalTensor<half> gmQPad, gmKPad, gmVT;
    gmQ.SetGlobalBuffer(reinterpret_cast<__gm__ T*>(q), qElems);
    gmKV.SetGlobalBuffer(reinterpret_cast<__gm__ T*>(kv), kvElems);
    gmIndices.SetGlobalBuffer(reinterpret_cast<__gm__ int32_t*>(indices),
                              indexElems);
    gmQPad.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(qPad), qPadElems);
    gmKPad.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(kPad), kPadElems);
    gmVT.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(vT), vTElems);

    TPipe pipe;
    TBuf<TPosition::VECCALC> qSrcBuf, kSrcBuf, qHalfBuf, kHalfBuf, vHalfBuf;
    TBuf<TPosition::VECCALC> packBuf, transposeBuf;
    pipe.InitBuffer(qSrcBuf, Q_TILE * sizeof(float));
    pipe.InitBuffer(kSrcBuf, K_TILE * sizeof(float));
    pipe.InitBuffer(qHalfBuf, Q_TILE * sizeof(half));
    pipe.InitBuffer(kHalfBuf, K_TILE * sizeof(half));
    pipe.InitBuffer(vHalfBuf, K_TILE * sizeof(half));
    pipe.InitBuffer(packBuf, BLOCK16_ELEMS * sizeof(half));
    pipe.InitBuffer(transposeBuf, BLOCK16_ELEMS * sizeof(half));
    LocalTensor<T> qSrc = qSrcBuf.Get<T>();
    LocalTensor<T> kSrc = kSrcBuf.Get<T>();
    LocalTensor<half> qHalf = qHalfBuf.Get<half>();
    LocalTensor<half> kHalf = kHalfBuf.Get<half>();
    LocalTensor<half> vHalf = vHalfBuf.Get<half>();
    LocalTensor<half> pack = packBuf.Get<half>();
    LocalTensor<half> trans = transposeBuf.Get<half>();

    const event_t evV2 = static_cast<event_t>(0);
    const event_t ev2V = static_cast<event_t>(1);
    const event_t evV3 = static_cast<event_t>(2);
    const event_t ev3V = static_cast<event_t>(3);
    const uint16_t dstQGap = static_cast<uint16_t>((dp - COLS) / 16);
    const uint16_t dstKGap = dstQGap;

    for (int32_t task = core; task < tasks; task += nCores) {
        const int32_t unit = task / nD;
        const int32_t d0 = (task - unit * nD) * COLS;
        const int32_t validW =
            (d0 < D) ? ((D - d0 < COLS) ? D - d0 : COLS) : 0;

        // Full-tile zeroing makes every qPad/kPad/vT element defined, including
        // whole padding chunks. Drain V before MTE2 overwrites valid rows.
        ZeroTile(qSrc, Q_TILE);
        ZeroTile(kSrc, K_TILE);
        SetFlag<HardEvent::V_MTE2>(evV2);
        WaitFlag<HardEvent::V_MTE2>(evV2);

        if (validW > 0) {
            const uint16_t blocks =
                static_cast<uint16_t>(validW * sizeof(T) / 32);
            const uint16_t srcQGap =
                static_cast<uint16_t>((D - validW) * sizeof(T) / 32);
            const uint16_t dstGap =
                static_cast<uint16_t>((COLS - validW) * sizeof(T) / 32);
            DataCopy(qSrc, gmQ[(static_cast<int64_t>(unit) * nh * D) + d0],
                     DataCopyParams(static_cast<uint16_t>(nh), blocks,
                                    srcQGap, dstGap));
            for (int32_t j = 0; j < nk; ++j) {
                const int32_t srcRow = gmIndices.GetValue(unit * nk + j);
                DataCopy(kSrc[j * COLS],
                         gmKV[static_cast<int64_t>(srcRow) * D + d0],
                         DataCopyParams(1, blocks, 0, 0));
            }
        }
        SetFlag<HardEvent::MTE2_V>(ev2V);
        WaitFlag<HardEvent::MTE2_V>(ev2V);
        ToHalf(qHalf, qSrc, Q_TILE);
        ToHalf(kHalf, kSrc, K_TILE);

        const int32_t validV =
            (d0 < hv) ? ((hv - d0 < COLS) ? hv - d0 : COLS) : 0;
        if (d0 < hvp) {
            if (validV > 0) {
                // kHalf is [128 keys,64 D]. Each 16x16 block is packed before
                // Transpose, then scattered into natural [64 D,128 keys] vHalf.
                for (int32_t b = 0; b < COLS / BLOCK16; ++b) {
                    for (int32_t a = 0; a < ROWS_K / BLOCK16; ++a) {
                        DataCopy(pack,
                                 kHalf[a * BLOCK16 * COLS + b * BLOCK16],
                                 DataCopyParams(BLOCK16, 1, 3, 0));
                        Transpose(trans, pack);
                        DataCopy(vHalf[b * BLOCK16 * ROWS_K + a * BLOCK16],
                                 trans, DataCopyParams(BLOCK16, 1, 0, 7));
                    }
                }
                if (validV < COLS) {
                    ZeroTile(vHalf[validV * ROWS_K],
                             (COLS - validV) * ROWS_K);
                }
            } else {
                ZeroTile(vHalf, K_TILE);
            }
        }

        SetFlag<HardEvent::V_MTE3>(evV3);
        WaitFlag<HardEvent::V_MTE3>(evV3);
        DataCopy(gmQPad[(static_cast<int64_t>(unit) * ROWS_Q * dp) + d0],
                 qHalf, DataCopyParams(ROWS_Q, COLS / BLOCK16, 0, dstQGap));
        DataCopy(gmKPad[(static_cast<int64_t>(unit) * ROWS_K * dp) + d0],
                 kHalf, DataCopyParams(ROWS_K, COLS / BLOCK16, 0, dstKGap));
        if (d0 < hvp) {
            DataCopy(gmVT[(static_cast<int64_t>(unit) * hvp * ROWS_K) +
                          d0 * ROWS_K],
                     vHalf, DataCopyParams(K_TILE / BLOCK16, 1, 0, 0));
        }
        // The next task reuses all UB tiles; drain their GM readers first.
        SetFlag<HardEvent::MTE3_V>(ev3V);
        WaitFlag<HardEvent::MTE3_V>(ev3V);
    }
    PipeBarrier<PIPE_ALL>();
}

}  // namespace

extern "C" __global__ __aicore__ void op73_ds_attn_prep_310p(
    GM_ADDR q, GM_ADDR kv, GM_ADDR indices,
    GM_ADDR qPad, GM_ADDR kPad, GM_ADDR vT,
    int32_t nUnits, int32_t nh, int32_t nk, int32_t D, int32_t dp,
    int32_t hv, int32_t hvp, int32_t dt,
    int64_t qElems, int64_t kvElems, int64_t indexElems,
    int64_t qPadElems, int64_t kPadElems, int64_t vTElems) {
    if (dt == 0) {
        PrepRun<half>(q, kv, indices, qPad, kPad, vT,
                      nUnits, nh, nk, D, dp, hv, hvp,
                      qElems, kvElems, indexElems,
                      qPadElems, kPadElems, vTElems);
    } else {
        PrepRun<float>(q, kv, indices, qPad, kPad, vT,
                       nUnits, nh, nk, D, dp, hv, hvp,
                       qElems, kvElems, indexElems,
                       qPadElems, kPadElems, vTElems);
    }
}
```

（基线中 `DataCopyParams(BLOCK16, 1, 3, 0)` 的字面量 3 仅对 COLS=64 正确；参数化列宽时必须换成 `(COLS - BLOCK16) / BLOCK16`，见"prep 列块加宽 srcGap 写死"卡。）

## 设计决策

- **为什么单 prep 而不是把 staging 并进主核**：主核是 unit 串行循环，staging 并入会拉长关键路径且改动 50/50 实证形；独立 prep 的任务二维划分（unit×列块）天然并行（8 核吃满），风险面隔离。
- **为什么保留 eager 回退而不是全量切 prep**：实测大 f16 形状（c33: units=28、D=512）8 核 prep 反而比 8 核 eager 慢（同例 prep 耗时约为 eager 路线的 1.2~1.34 倍）→ 用任务量阈值路由（`units*(Dp2/128) > 32` 走 eager），数据驱动不硬切。
- **放弃的候选**：f16 128 列块（压任务数）——srcGap 修复后精度过但性能病态（判负，未保留）；f32 128 列块 wall 预筛仅改善 0.8-2.2%，不值得再开一轮路由变更，记录为不采用。
- **路线档位**：recommended_fastpath（与主核优化正交，合并后仍各自可回退）。

## 性能影响

- 相对 eager staging 路线（同算子同构建）：prep 路线整轮代表例几何平均约 1.21 倍（约 +21%）；逐例 Asc 时间相对该例 eager 路线均有下降（c30/c37/c40 为代表例），大 f16 例（c33/c43）保持 eager 不回退（相对差 <1%）（来源平台：310p）。
- v1（全 prep 无路由）相对 eager 路线仅约 +16%，且 c33 相对基线明显回退（约三成档），证明路由必要。

## 预防

- 合并 staging 前先用 op_summary 把 eager 链的任务构成与耗时列出（本例 PadV×3+Cast×2+Gather+Transpose+Fill），确认固定开销占比再动工。
- 合并后必须做"误差逐位一致"对账（50 例 max_abs 与基线逐案相同），这是 staging 数值轨迹未变的最强证据。

## 验证信号

- 精度：50/50 PASS、0 respawn，50 个 `max_abs_ours_vs_gold` 与基线逐案完全相同（来源平台：310p；证据等级：tool_observed）。
- 性能：最终干净轮代表例几何平均相对原 eager staging 路线约 1.21 倍（约 +21%），Valid 10/50，`ref_error/asc_error` 全空；v1 完整轮相对 eager 路线约 +16%（来源平台：310p；证据等级：tool_observed）。
- 回归隔离：c33/c43 走 legacy 后与该例基线耗时的相对差回到 1% 以内，与基线一致（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 未决项：8 核 prep 与 8 核 eager 的交叉点只按任务量阈值（32）近似，未做逐形状精确择优；后续可用 host 侧形状查表细化。
- 大 f16 形状走 eager 意味着这些形状的 staging 固定开销仍在——是后续（N64 收窄轮）在主核侧消化的。

## 坏实践

- 用"核数少=省资源"直觉全量切 prep：8 核 prep 在大形状上输给 8 核 eager，必须按形状路由。
- 见部分 case 回退就把整包撤掉：回退域=任务量超阈值形状，其余 8 例相对 eager 路线均有收益（c30/c37/c40 为代表例）。
