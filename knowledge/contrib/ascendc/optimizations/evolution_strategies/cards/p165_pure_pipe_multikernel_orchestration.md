---
type: Optimization
title: 'P165: 纯 Cube / 纯 AIV 分段多 kernel 编排（launch 边界即同步）'
description: 把整条 attention-backward 链拆成若干只含一种执行单元的 launch：GEMM 全部走 ASCENDC_CUBE_ONLY（AIV 立即退出），pack/面板/scale/unpack 全部走纯 AIV；host 顺序编排，kernel 边界提供同步，不用 MIX 跨核握手。
tags:
- task.optimization
- topic.implementation.pipeline
- topic.programming_model.execution_unit.cube
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/sijiaali/cannbot-knowledge/merge_requests/2
  role: evidence
created_at: '2026-11-25T00:00:00Z'
updated_at: '2026-11-26T01:48:34Z'
platforms:
- a2
---

# P165: 纯 Cube / 纯 AIV 分段多 kernel 编排（launch 边界即同步）

## 核心思想

对“GEMM 链 + 逐元素/面板/scale 中间段”的算子，有两种典型组织方式：

1. **单 kernel MIX 融合**：AIC 和 AIV 在同一 launch 内用 CrossCore flag 做 tile 级生产者-消费者。
2. **纯执行单元分段**：每个 launch 只跑一种核，host 顺序下发，kernel 边界即全局同步。

本策略是第 2 种。以 attention backward 为例，整条链被拆成 5–8 个 launch：

```
pack (AIV) → S/dP NT (Cube, 合并 2BH) → dc: P/G 面板 (AIV)
→ dV/dK TA (Cube, 1 或 2 个) → dQ NN (Cube) → scalecast (AIV) → unpack[_sc] (AIV)
```

GEMM kernel 用 `#define ASCENDC_CUBE_ONLY` + `if (g_coreType == AIV) return;`；AIV kernel 用 `if ASCEND_IS_AIV { ... }`。launch 之间由 stream 顺序保证 GM 可见性（同 launch 内 MTE3 写→MTE2 读不可靠）。

适用前提：阶段之间是粗粒度数据依赖（整块 S、整块 P/G），每个阶段都能独立吃满一种核。不适用于 cube/vector 在 tile 级高度交错的场景（如 FA 主循环）；那类场景应改用单 kernel MIX。

## 适用场景

- attention backward 或“GEMM 链 + 逐元素/面板/scale 中间段”的算子：阶段之间是粗粒度数据依赖，每个 stage 都能独立吃满一种核。
- 需要避开同 launch 内 MTE3 写→MTE2 读的不可靠可见性，且能接受中间量走 fp32 GM 面板。
- 不适用于 cube/vector 在 tile 级高度交错的场景（如 FA 主循环）；那类应走单 kernel MIX（P121）。
- launch 数不是越少越好：判据是每个 launch 是否有独立可并行的工作。

## 验证证据（实测）

全量 case、同设备背对背、task-time 口径：

| 算子 | 场景 | 全量 case | 设备时长（asc / ref） | geomean（vs PyTorch） |
|---|---|---|---|---|
| 70_ScaledDotProductAttentionBackward | 纯 Cube / 纯 AIV 分段编排；无单独子集 | 50/50 | 461.87 / 607.24 us | 1.3147× |

- 本卡为 `draft`：归档包没有逐 trick 隔离 A/B，上表是算子级读数，不能当作本卡策略的隔离收益。
- 同一算子的其他反向策略改动（本批纳入 P165/P166）共享该算子级读数；子集差异与 dtype/shape 混杂，只说明方向。
- 证据来自原分析环境的优化归档实现；当前工作副本未包含该归档集，复现前需补齐。

## 代码骨架

```cpp
// 纯 Cube GEMM 入口（sdpa_gemm.h）
#define ASCENDC_CUBE_ONLY
#include "kernel_operator.h"
#include "lib/matmul_intf.h"

__aicore__ inline void Run(GM_ADDR a, GM_ADDR b, GM_ADDR c, GM_ADDR workspace, GM_ADDR tilingGm)
{
    // KFC workspace 必须在 AIV 早退之前对 ALL cores 生效（910B legacy launch 要求）
    AscendC::SetSysWorkspaceForce(workspace);
    if (g_coreType == AscendC::AIV) { return; }      // 纯 Cube：AIV 立即退出
    if ASCEND_IS_AIC { SetAtomicNone(); SetMaskNorm(); SetLoadDataBoundary(0); SetLoadDataPaddingValue(0); }
    ...
    mm.IterateAll(cGlobal_[cOff], 0);
}
```

```cpp
// 纯 AIV 阶段入口（sdpa_dc.cpp）
extern "C" __global__ __aicore__ void sdpa_dc(GM_ADDR s, GM_ADDR dp, ..., int64_t causal, ...)
{
    if ASCEND_IS_AIV {
        SdpaDcPipeT(s, dp, ..., causal, ...);   // 只做 vector：搬入、exp/mask、面板写
    }
}
```

```cpp
// host：kernel 边界即同步，中间量全走 at::empty 的 GM 张量
EXEC_KERNEL_CMD(sdpa_pack,       bd, grad_output, query, key, value, ...);   // AIV
EXEC_KERNEL_CMD(sdpa_gemm_nt_fp32,bd, aBuf, bBuf, C1, ws, tiling);          // Cube
EXEC_KERNEL_CMD(sdpa_dc,         bd, S, dP, logsumexp, ..., P1, G1, ...);    // AIV
EXEC_KERNEL_CMD(sdpa_gemm_ta_fp32,bd, PG, aBuf, C2, ws, tiling);            // Cube
EXEC_KERNEL_CMD(sdpa_gemm_nn_fp32,bd, G1, kf, dQ0, ws, tiling);             // Cube
EXEC_KERNEL_CMD(sdpa_scalecast,  bd, dV0, dK0, dQ0, dVp, dKp, dQp, ...);    // AIV
EXEC_KERNEL_CMD(sdpa_unpack_sc,  bd, dQ0, dK0, dVf, dQ, dK, dV, ...);      // AIV
```

## 关键修改点

1. **按执行单元切 stage，而不是按数学公式切**：一个 stage 内如果同时有 cube 和 vector，就再拆。`dc` 把“dterm 行归约 + exp + 面板写”合成一个 AIV stage，因为全是 vector；`S/dP` 合成一个 Cube stage，因为同形。
2. **每个 stage 独立 tiling**：GEMM 用 `MatmulApiTiling + 多核扩展`，AIV 用 `min(aivCores, tasks)`；两边不共享 UB/L1 预算，互不挤压。
3. **中间量用 `at::empty`**：Matmul API 的 lib workspace 会先写后读，AIV stage 会整块覆盖自己写出的区域；因此不需要 `zeros`。只有“写入范围 < 读取范围”的区域才需要零初始化。
4. **GEMM 侧的 AIV 早退顺序**：`SetSysWorkspaceForce` 必须先于 `if (g_coreType == AIV) return;`，否则 KFC workspace 桥接失败（910B legacy launch 要求）。
5. **AIV 侧的 `if ASCEND_IS_AIV` 必须包住全部逻辑**：纯 AIV kernel 常以 MIX 类型下发（blockDim 按 AIC 数或 AIV 数），AIC 上不能执行 vector 指令。
6. **中间量的 dtype 是主要成本**：S/P/G 面板都是 fp32 GM 面板；分段的代价就是这些 GM 往返。若中间量能留在 UB/L1 且 tile 级交错，应改用 MIX。
7. **不要和同 launch GM 写后读混用**：分段架构的同步完全依赖 launch 边界；若为了省 launch 把两个 stage 合进一个 kernel 且后者读前者刚写的 GM，就会踩不可靠可见性。
8. **stage 合并/短路按 shape 决策**：小 shape 时把 `scalecast + unpack` 合成 `unpack_sc`，或少发一个 TA；大 shape 时宁可多一个 launch 也要省掉 fp32 往返。launch 数不是越少越好，判据是“每个 launch 是否有独立可并行的工作”。

## 常见陷阱

- ❌ **AIV 早退写在 `SetSysWorkspaceForce` 之前** → KFC workspace 未桥接，GEMM 挂死或读错。
- ❌ **纯 Cube kernel 里残留 vector 代码**：编译可能通过，但 AIC 无向量单元，运行挂死（`aicore timeout 507014` 是平台事实）。
- ❌ **stage 拆得太细**：每个 launch 有固定开销；launch-bound 的小 shape（如 `Sq/Sk ∈ {1,4,8}`）会被固定开销主导。
- ❌ **中间量不做零填充/边界处理**：分段后每个 stage 都可能读到上一个 stage 的 padding 区域。
- ⚠️ **一个 binary 里塞多个 MIX kernel**：可能触发 `RegisterAscendBinary 107000`；按 dtype/form 拆多个 `.cpp` 时要遵守构建约束。
- ⚠️ **把 `at::empty` 当成“已初始化”**：只有 stage 会全量覆盖的区域才安全；AIV stage 跳过的块必须显式零填。
- ⚠️ **用 launch 数换实现简单，但不要宣称“launch 越少越快”**：融合适合 tile 级交错的密集计算，分段适合粗粒度 stage；判据是 stage 间是否有可重叠的 tile 级工作。

## 与相邻策略的关系

- **P145（多 launch 纯 AIV 流水）**：区别——P145 只讨论纯 AIV；P165 是纯 Cube + 纯 AIV 的分段编排（GEMM 用 `ASCENDC_CUBE_ONLY`，逐元素用纯 AIV）。关联——同一“launch 边界即同步”原则，P165 把执行单元扩展到 Cube。
- **P121（FA SplitFuse CV 流水）**：区别——P121 是单 kernel 内的 CrossCore flag 流水，追求 tile 级重叠；P165 是跨 launch 的纯执行单元分段，放弃重叠换确定性。关联——按阶段粒度选择：粗粒度用 P165，tile 级交错用 P121。
- **P163（分阶段 launch 的 Cube/AIV 分工）**：区别——P163 是 forward attention 的固定 4 段（qk/soft/pv/out），QK/PV 用 Cube、softmax 用 AIV；P165 是 backward 链的纯单元分段（GEMM 全 Cube、pack/scale/unpack 全 AIV，5-8 段）。关联——同一族“多 launch + stream 顺序”，P165 更通用（纯单元），P163 是 forward 的具体拓扑。
- **P88（多阶段计算拆分）**：区别——P88 是 kernel 内的阶段拆分与资源重分配；P165 是把阶段拆到不同 launch 并绑定执行单元。关联——两者可组合：先用 P88 划阶段，再用 P165 落 launch。
- **P143（host launch 合并）**：区别——P143 减少 launch；P165 故意多 launch 换同步确定性。关联——P165 的 host 侧仍可用 P143 的 tiling 缓存摊薄每段启动开销。

## 代码搜索关键词

```bash
grep -nE "ASCENDC_CUBE_ONLY|g_coreType == AscendC::AIV|SetSysWorkspaceForce" kernel/*.cpp kernel/*.h
grep -nE "EXEC_KERNEL_CMD|aclrtlaunch_" kernel/pybind11.cpp
grep -nE "ASCEND_IS_AIV|ASCEND_IS_AIC" kernel/*.cpp kernel/*.h
```
