---
type: Optimization
title: "删除切分后可证明恒等的广播节点"
description: "仅删除输入输出映射恒等的广播节点；不同时下沉仍必要的广播。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/identity_broadcast_node_elimination/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：删除切分后可证明恒等的广播节点

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/identity_broadcast_node_elimination.md#L48)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅删除输入输出映射恒等的广播节点；不同时下沉仍必要的广播。

## 2. 性能问题模式

本策略对应的候选瓶颈模式：wasted_work, instruction_overhead。这些是来源覆盖的候选症状，不证明当前原因成立。先用当前采集产物定位对应的源码位置；若症状来自其他独立原因，按实际原因选择策略。

## 3. 正确性红线

- 只有证明每个有效输出元素的物理读取地址在删除前后均相同，才可删除。步长相同仍须核对形状、有效域与别名。
- 删除恒等广播节点后，下游张量的形状、步长与广播语义契约必须仍严格成立。

## 4. 泛化条件

- 已按真实块内索引证明广播前后每个有效输出读取同一物理元素，并能保持各消费者的 shape、stride 和尾块语义。
- 广播扩大有效域、改变消费者的物理索引，或删除会影响视图、别名或副作用时，保留节点。

## 5. 实施步骤

1. 绑定当前基线、采集和源码位置，确认实际原因与本策略核心动作对应。
2. 将本策略核心动作映射到目标代码/API：仅删除输入输出映射恒等的广播节点；不同时下沉仍必要的广播。
3. 仅实现本条和保证正确性必需的联动，固定其他独立开关；保留原路径用于对照和回退。
4. 在边界 case 上验证覆盖、精度与生命周期，再采集直接观测量：instruction_count, intermediate_traffic_bytes, kernel_duration；这些观测量需结合具体改法选择，不能只报总时。
5. 使用同一正式口径比较目标耗时与噪声，逐项记录实现偏差、未知项和回退；组合试验另立记录。

## 6. LLM 前置问题

能否逐块核对原广播和直读的地址映射？分叉消费者是否都接受原 shape 和 stride？是否仍需为某条路径实际展开广播？

## 7. 验收标准

固定输入、设备与工具链，只切换本卡动作做基线对照；直接观测 `instruction_count, intermediate_traffic_bytes, kernel_duration`（对应瓶颈 `wasted_work, instruction_overhead`）及端到端耗时，并验证尾块、边界 shape 与数值精度无回归。

该策略来自机制文档先验，来源于源库实际算子优化案例整理，迁移到新算子时须按正文边界复核；若直接指标未改善或任一正确性/精度项不通过，应回退基线。源库硬件分类不等于本卡已验证的平台。

## 检索卡（短卡）

动作：仅删除输入输出映射恒等的广播节点；不同时下沉仍必要的广播。
适用：已按真实块内索引证明广播前后每个有效输出读取同一物理元素，并能保持各消费者的 shape、stride 和尾块语义。
限制：只有证明每个有效输出元素的物理读取地址在删除前后均相同，才可删除。步长相同仍须核对形状、有效域与别名。
范围：分块后的广播索引及其消费者的数据布局。
检索词：identity_broadcast_node_elimination、redundant_compute_elimination、wasted_work、instruction_overhead、instruction_count、intermediate_traffic_bytes、kernel_duration。
机会：采集定位到 wasted_work、instruction_overhead 位于关键路径，且可通过 instruction_count、intermediate_traffic_bytes、kernel_duration 直接验证改善。
代价：若未核对下游隐式形状/步长契约，删除恒等节点可能导致运行时 shape 校验失败。
