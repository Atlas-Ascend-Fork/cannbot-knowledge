---
title: "Reduction 归约算子合轴判定、AR/ARA 场景路由与分块参数对齐规则"
summary: "归约类算子 Host Tiling 先合轴得到单轴 AR/ARA 或多轴序列，再按单行能否全载入 UB 选择 FullLoad 或 ColSplit/RowSplit，并严格区分有效长度与对齐长度的使用位置。"
use_when:
  - "设计 ReduceSum、Softmax、LayerNorm、RMSNorm 或 ArgMax 的 Host Tiling 分核与 UB 切分方案"
  - "多维归约轴组合复杂，需要判断走 AR 还是 ARA 模式以及全载与分载分界"
  - "归约尾块非 32 字节对齐，拿不准搬运长度、Reduce 计数与 UB 偏移该填对齐值还是有效值"
platforms: [a2, a3, 950]
exec_model: [regbase]
scope: [host, kernel]
tags: [domain/tiling, domain/memory-layout, mechanism/ub-capacity, technique/align-tile]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/1957a528696c71f2c77d4815426626722b2024f2/modules/skills/design/asc-harness-design-plan-tiling/references/reduction/patterns.md"
---

# Reduction 归约算子合轴判定、AR/ARA 场景路由与分块参数对齐规则

## 适用条件

适用于 Ascend A2、A3 及 Ascend 950 架构上的 Reduction 类算子 Host Tiling 设计。规划 UB 预算前须先通过硬件事实库核实目标 SoC 的单核可用 UB 容量，且 DAV_2201 的 UB Vector 接口与 DAV_3510 的 RegBase VF 接口不可混用。

## 要点

1. **Step 0 合轴化简**：将输入各维度分别标记为保留轴 `A` 或归约轴 `R`；先剔除长度为 1 且内存连续的冗余维，再将相邻同类型轴相乘合并。例如 `shape=[2, 100, 4]`、`axes=[1, 2]` 经 `A,R,R` 合并为 `[2, 400]` 即单轴 `AR`；若出现 `A,R,A,R,A` 交替序列，则属于多轴归约，须展开为嵌套循环并在每一层归约轴上按单轴路由判定。
2. **Step 1 按尾维 `A0` 划分 AR 与 ARA 模式**：
   - **AR 模式（`A0 = 1`，归约轴在最内维）**：每行 `R` 个元素在内存连续，使用连续行归约接口。若单核 UB 预算至少能容纳一整行数据及所需临时缓冲，选 `AR-FullLoad`（整行常驻 UB，一次搬入复用中间结果）；否则选 `AR-ColSplit`（沿列方向分段搬入 `Ar < R` 元素，跨分段做 Max/Add 归并）。全轴归约属于 `A1 = 1, A0 = 1` 的 AR 特例。
   - **ARA 模式（`A0 > 1`，归约轴非最内维）**：沿外层 `A1` 分核后，单次处理 `[R, A0_inner]` 二维连续块。若 UB 能一次容纳全部 `R * tileA0Len`（按 32B 对齐），选 `ARA-FullLoad`；否则选 `ARA-RowSplit` 按归约轴分段累加。`axis=0` 属于 `A1 = 1` 的 ARA 特例。
3. **Step 2 叠加四个正交算法维度**：分载场景需单遍流式计算均值方差时选 Welford Online；`R` 极大而 `A` 过小导致多核并行度不足时选 Group Reduce 跨核归约；大向量求和精度敏感时采用二分累加；需要同时输出极值下标时走 With-Index 路径。
4. **有效长度 `rLength` 与对齐长度 `rLengthAlign` 的强制分工**：
   - 补齐搬运的 `blockLen` 与归约接口的有效元素计数 `count` **必须填有效值 `rLength`**，避免把对齐脏数据纳入累加或极值计算；
   - UB 内行偏移 `rowOffset` 与 Buffer 字节分配大小 **必须填对齐值 `rLengthAlign`**，满足 32B 硬件地址对齐约束。
5. **归约后标量广播收口**：AR 归约产出单行标量后，若需与整行向量做逐元素加乘，优先直接调用 `asc_add_scalar` / `asc_mul_scalar` 一步完成，替代先填充向量再逐元素运算的冗余链路。

## 验证与边界

交付 Tiling 方案时须覆盖整行对齐、非 32B 对齐短尾、单行超 UB 触发 ColSplit、以及外维极小触发跨核归约四类边界用例，并核对所有核处理的逻辑行集合无遗漏、无重复。本指南只定义分核与分块决策，具体芯片的 UB 字节上限与 C API 参数签名须分别以硬件事实库与接口索引核验结果为准。

## 来源与关联

- 来源文档：`patterns.md`（https://gitcode.com/ascendc-agent/workbench/blob/1957a528696c71f2c77d4815426626722b2024f2/modules/skills/design/asc-harness-design-plan-tiling/references/reduction/patterns.md）。
- 融合归约的 UB 状态常驻优化设计见 [融合算子 Online Softmax UB 状态跨循环常驻与双缓冲流水优化](../../optimization/pipeline/op-reduce-state-residency.md)。
