---
type: Optimization
title: 按真实有效尺寸收缩 MatMul Tiling 覆盖
description: Host Tiling 若按填充尺寸生成无效输出块，可在保持指令对齐的前提下按真实尺寸收缩覆盖。
tags:
- task.optimization
- topic.tiling
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/tiling_clamp_to_true_extent/strategy.md
  role: supporting
created_at: '2026-12-01T09:17:00Z'
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：按真实有效尺寸收缩 MatMul Tiling 覆盖

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/tiling_clamp_to_true_extent.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

按真实有效尺寸收缩 MatMul Tiling 覆盖

## 2. 性能问题模式

- 候选瓶颈模式：`wasted_work, fixed_per_operation_cost, task_granularity_mismatch`（需结合目标算子采集产物与源码结构确认）。

## 3. 正确性红线

- 逻辑 M/N、每块有效范围和物理 stride 分别从 Host 传递到实际 Device 分支。
- 对齐加载与填充按目标合法布局实施，尾块有效输出不得越界。K 分组与累加次序沿用原合同。
- 确认缩减后每个有效输出恰被一块覆盖，零尺寸与整块形状分别回归。

## 4. 泛化条件

适用范围以 LSTM 中按真实 M/N 组织输出和处理尾块的路径为例。逻辑有效范围、物理存储步长和合法对齐加载分别核对。参见[A3 有效范围实现](../../../operators/aclnn/nn/rnn/lstm.md)和[950 有效范围实现](../../../operators/direct/nn/rnn/lstm_950.md)。

- 源库登记参考范围：`dtypes=int8, float16, bfloat16, float32`、`layouts=ND, NZ, tiled, grouped`。
- 目标芯片、工具链与接口需经实际核验；未实测前保持 `draft`。

## 5. 实施步骤

1. 绑定当前基线、采集数据与源码关键路径。
2. 按本策略主干预实施最小独立改动，保留原路径作对照与回退。
3. 在边界 shape、尾块与特殊值上完成精度回归后，再做端到端性能对照。

## 6. LLM 前置问题

- 本条策略对应哪一处具体关键路径瓶颈？其余优化开关是否已固定？
- 改动涉及的容量、对齐、尾块、同步配对与精度合同是否均已逐项证明？
- 观测到的直接指标未改善或精度回归时，回退路径是否完好？

## 7. 验收标准

## 检索卡（短卡）

动作：按真实有效尺寸收缩 MatMul Tiling 覆盖
适用：适用范围以 LSTM 中按真实 M/N 组织输出和处理尾块的路径为例。
限制：须满足正文正确性红线与回退条件；当前为未实测 draft 先验。
范围：MatMul Host Tiling 的有效 M/N 覆盖和尾块。
检索词：tiling_clamp_to_true_extent、tiling_parameter_selection、wasted_work、fixed_per_operation_cost、task_granularity_mismatch、padding_or_tail_ratio、work_unit_distribution、tail_idle_time、kernel_duration。
机会：候选瓶颈模式：`wasted_work, fixed_per_operation_cost, task_granularity_mismatch`（需结合目标算子采集产物与源码结构确认）。
代价：动态尺寸须重算任务与尾块；填充块承担必需副作用时须保留原路径或对应填充。
