---
type: Optimization
title: "向量外循环分组长度调整以摊薄循环壳"
description: "仅调整外循环分组长度，固定有效工作量与并发数，分别比较吞吐和绝对延迟。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.precision, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/vector_outer_loop_amortization/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：向量外循环分组长度调整以摊薄循环壳

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/vector_ilp_concurrency_saturation.md#L6)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅调整外循环分组长度，固定有效工作量与并发数，分别比较吞吐和绝对延迟。

## 2. 性能问题模式

本策略对应的候选瓶颈模式：instruction_overhead, pipeline_bubble。这些是来源覆盖的候选症状，不证明当前原因成立。先用当前采集产物定位对应的源码位置；若症状来自其他独立原因，按实际原因选择策略。

## 3. 正确性红线

- 访存外提不得改变数据依赖（每一路、每一轮必须取不同数据）。
- 并发路数增加不得破坏累加与写入次序语义。
- 吞吐提升必须用同口径计量（每周期元素数或等效浮点吞吐），不能只看总时间。
- 微基准结论落回算子前，须在小规模真实用例上验证。

## 4. 泛化条件

- 外循环迭代之间具有可合法合组的工作，固定控制成本显著，保持每路并发数时还能增大处理组。
- 组合会改变每轮依赖、超过寄存器或 UB 可用量，或者只提高吞吐却使关键路径延迟超过要求时，保留原组。

## 5. 实施步骤

1. 绑定当前基线、采集和源码位置，确认实际原因与本策略核心动作对应。
2. 将本策略核心动作映射到目标代码/API：仅调整外循环分组长度，固定有效工作量与并发数，分别比较吞吐和绝对延迟。
3. 仅实现本条和保证正确性必需的联动，固定其他独立开关；保留原路径用于对照和回退。
4. 在边界 case 上验证覆盖、精度与生命周期，再采集直接观测量：instruction_count, head_tail_overhead, kernel_duration；这些观测量需结合具体改法选择，不能只报总时。
5. 使用同一正式口径比较目标耗时与噪声，逐项记录实现偏差、未知项和回退；组合试验另立记录。

## 6. LLM 前置问题

每组处理多少有效元素？放大后剩余尾组如何覆盖？在相同工作量、并发数和搬运位置下对照控制占比与单次延迟。

## 7. 验收标准

固定输入、设备与工具链，只切换本卡动作做基线对照；直接观测 `instruction_count, head_tail_overhead, kernel_duration`（对应瓶颈 `instruction_overhead, pipeline_bubble`）及端到端耗时，并验证尾块、边界 shape 与数值精度无回归。

该策略来自机制文档先验，来源于源库实际算子优化案例整理，迁移到新算子时须按正文边界复核；若直接指标未改善或任一正确性/精度项不通过，应回退基线。源库硬件分类不等于本卡已验证的平台。

## 检索卡（短卡）

动作：仅调整外循环分组长度，固定有效工作量与并发数，分别比较吞吐和绝对延迟。
适用：外循环迭代之间具有可合法合组的工作，固定控制成本显著，保持每路并发数时还能增大处理组。
限制：访存外提不得改变数据依赖（每一路、每一轮必须取不同数据）。
范围：向量外循环的处理组大小、循环开销和尾组。
检索词：vector_outer_loop_amortization、loop_restructuring、instruction_overhead、pipeline_bubble、instruction_count、head_tail_overhead、kernel_duration。
机会：采集定位到 instruction_overhead、pipeline_bubble 位于关键路径，且可通过 instruction_count、head_tail_overhead、kernel_duration 直接验证改善。
代价：扩大分组会增加同时存活的数据和尾部处理开销；粗分组也可能降低铺核。
