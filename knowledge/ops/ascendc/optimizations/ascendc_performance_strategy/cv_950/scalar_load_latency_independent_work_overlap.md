---
type: Optimization
title: "标量读延迟用独立计算填充"
description: "仅重排可证明独立的标量读写与计算；保持地址、运算和同步语义。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.precision, topic.programming_model.execution_unit.scalar]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/scalar_load_latency_independent_work_overlap/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：标量读延迟用独立计算填充

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/scalar_instruction_cpi_cheapening.md#L46)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅重排可证明独立的标量读写与计算；保持地址、运算和同步语义。

## 2. 性能问题模式

本策略对应的候选瓶颈模式：dependency_stall, backpressure, pipeline_bubble。这些是来源覆盖的候选症状，不证明当前原因成立。先用当前采集产物定位对应的源码位置；若症状来自其他独立原因，按实际原因选择策略。

## 3. 正确性红线

- 只移动地址和结果互不依赖的指令，保留别名写读、屏障和发布顺序。


## 4. 泛化条件

- Scalar 读回值进入依赖链之前，有地址和输入均已就绪的独立算术或另一笔读取，且反汇编或流水采样显示读延迟暴露。
- 候选移动跨越可能别名的写入、屏障、寄存器或地址定义时，保持原顺序。

## 5. 实施步骤

1. 绑定当前基线、采集和源码位置，确认实际原因与本策略核心动作对应。
2. 将本策略核心动作映射到目标代码/API：仅重排可证明独立的标量读写与计算；保持地址、运算和同步语义。
3. 仅实现本条和保证正确性必需的联动，固定其他独立开关；保留原路径用于对照和回退。
4. 在边界 case 上验证覆盖、精度与生命周期，再采集直接观测量：dependency_stall_time, pipe_idle_time, kernel_duration；这些观测量需结合具体改法选择，不能只报总时。
5. 使用同一正式口径比较目标耗时与噪声，逐项记录实现偏差、未知项和回退；组合试验另立记录。

## 6. LLM 前置问题

哪条指令首次消费读值？中间能插入哪些无别名、无状态依赖的工作？重编后比较读等待和额外活跃寄存器。

## 7. 验收标准

固定输入、设备与工具链，只切换本卡动作做基线对照；直接观测 `dependency_stall_time, pipe_idle_time, kernel_duration`（对应瓶颈 `dependency_stall, backpressure, pipeline_bubble`）及端到端耗时，并验证尾块、边界 shape 与数值精度无回归。

该策略来自机制文档先验，来源于源库实际算子优化案例整理，迁移到新算子时须按正文边界复核；若直接指标未改善或任一正确性/精度项不通过，应回退基线。源库硬件分类不等于本卡已验证的平台。

## 检索卡（短卡）

动作：仅重排可证明独立的标量读写与计算；保持地址、运算和同步语义。
适用：Scalar 读回值进入依赖链之前，有地址和输入均已就绪的独立算术或另一笔读取，且反汇编或流水采样显示读延迟暴露。
限制：只移动地址和结果互不依赖的指令，保留别名写读、屏障和发布顺序。
范围：设备 Scalar 取数与无数据依赖指令的发射顺序。
检索词：scalar_load_latency_independent_work_overlap、instruction_issue_scheduling、dependency_stall、backpressure、pipeline_bubble、dependency_stall_time、pipe_idle_time、kernel_duration。
机会：采集定位到 dependency_stall、backpressure、pipeline_bubble 位于关键路径，且可通过 dependency_stall_time、pipe_idle_time、kernel_duration 直接验证改善。
代价：独立工作提前可能延长寄存器寿命并引入 spill，重编后同时比较读等待和整段用时。
