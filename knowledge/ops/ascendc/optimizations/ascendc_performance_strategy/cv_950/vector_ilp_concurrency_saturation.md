---
type: Optimization
title: "增加独立向量指令链并发以覆盖依赖延迟"
description: "在访存和外层循环固定的条件下扫描向量链并发数，核对真实依赖、寄存器压力与吞吐。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/vector_ilp_concurrency_saturation/strategy.md
  role: supporting
created_at: "2026-12-02T06:22:00Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：增加独立向量指令链并发以覆盖依赖延迟

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/vector_ilp_concurrency_saturation.md#L1)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅扫描独立指令链并发数；保持访存位置与外循环长度，受寄存器与队列预算约束。

## 2. 性能问题模式

本策略对应的候选瓶颈模式：dependency_stall, backpressure, pipeline_bubble。这些是来源覆盖的候选症状，不证明当前原因成立。先用当前采集产物定位对应的源码位置；若症状来自其他独立原因，按实际原因选择策略。

## 3. 正确性红线

- 判断真实读写依赖及共享临时槽。一份只读输入可以供多个独立链使用；不得打乱同一输出的累加、写入或同步顺序。
- 核算活跃寄存器、掩码、队列槽与缓冲生命周期。检查增加并发是否引入寄存器溢出、额外访存或队列反压。

## 4. 泛化条件

- 剖析显示向量流水因真数据依赖出现空泡，且存在多个彼此独立、可用不同临时槽执行的链。
- 独立链数增加后发生 spill、掩码或寄存器预算不足，或访存已成为主瓶颈时回退较低并发档。

本卡以 950 的 RegBase 向量指令为范围。按[VF 双发射条件](../../../guides/operator_practice/simd_operator_optimization/vector_compute/vf_optimization/dual_issue_optimization.md)核对目标指令与依赖，再通过剖析确认双发射和实际吞吐。

## 5. 实施步骤

1. 绑定当前基线、采集和源码位置，确认实际原因与本策略核心动作对应。
2. 将本策略核心动作映射到目标代码/API：仅扫描独立指令链并发数；保持访存位置与外循环长度，受寄存器与队列预算约束。
3. 仅实现本条和保证正确性必需的联动，固定其他独立开关；保留原路径用于对照和回退。
4. 在边界 case 上验证覆盖、精度与生命周期，再采集直接观测量：dependency_stall_time, pipe_idle_time, kernel_duration；这些观测量需结合具体改法选择，不能只报总时。
5. 使用同一正式口径比较目标耗时与噪声，逐项记录实现偏差、未知项和回退；组合试验另立记录。

## 6. LLM 前置问题

哪些输出链没有写冲突？新增链数占多少寄存器和缓冲？固定访存和工作量，对照空泡、spill 与总耗时。

## 7. 验收标准

用相同工作量比较依赖停顿、流水空泡、等效吞吐和 kernel 总耗时。将微基准结论用真实小规模算子和尾块复核；若额外开销抵消收益或数值语义变化，则恢复原并发数。

该策略来自机制文档先验，来源于源库实际算子优化案例整理，迁移到新算子时须按正文边界复核；若直接指标未改善或任一正确性/精度项不通过，应回退基线。源库硬件分类不等于本卡已验证的平台。

## 检索卡（短卡）

动作：当采集显示向量流水存在由依赖链造成的等待时，保持访存位置和外层循环长度，只扫描可独立发射的向量链数。
适用： 950 的 RegBase 向量指令。
限制：判断真实读写依赖及共享临时槽。一份只读输入可以供多个独立链使用；不得打乱同一输出的累加、写入或同步顺序。
范围：向量关键路径的独立指令链、发射并行与寄存器压力。
检索词：vector_ilp_concurrency_saturation、instruction_issue_scheduling、dependency_stall、backpressure、pipeline_bubble、dependency_stall_time、pipe_idle_time、kernel_duration。
机会：采集定位到 dependency_stall、backpressure、pipeline_bubble 位于关键路径，且可通过 dependency_stall_time、pipe_idle_time、kernel_duration 直接验证改善。
代价：核算活跃寄存器、掩码、队列槽与缓冲生命周期。检查增加并发是否引入寄存器溢出、额外访存或队列反压。
