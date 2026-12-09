---
type: Optimization
title: "组内状态向量聚合以减少逐项标量判定"
description: "在既定状态归属内仅改聚集和聚合判定；不同时重新分核或减少全核同步。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.implementation.synchronization]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/status_poll_vector_aggregation/strategy.md
  role: supporting
- resource: cann-ops-raw/ascendc/ops-transformer/be33d95bb755cedec3108f70805c1874d1792540/mc2/distribute_barrier/op_kernel/distribute_barrier.h
  role: implementation
- resource: cann-ops-raw/ascendc/ops-transformer/be33d95bb755cedec3108f70805c1874d1792540/mc2/distribute_barrier_extend/op_kernel/distribute_barrier_extend.cpp
  role: implementation
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：组内状态向量聚合以减少逐项标量判定

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档，正文保留 A3 的 DistributeBarrier 实现供对照。应用时以目标版本的状态布局和同步约束为准。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/status_poll_partition_vector_digest.md#L42)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

在轮询的归属已经确定、同组有多个就绪项且逐项判断开销可见时，保留原分核和同步位置，比较向量化读取、比较与聚合是否能减少标量工作。

## 2. 性能问题模式

本策略对应的候选瓶颈模式：scalar_overhead。这些是来源覆盖的候选症状，不证明当前原因成立。先用当前采集产物定位对应的源码位置；若症状来自其他独立原因，按实际原因选择策略。

## 3. 正确性红线

- 按生产者逐项对照协议定义的当前轮次。需要求和时，先把每项对当前轮次的判断归一为独立 0/1 完成位，再用完成位之和对比期望生产者数。单调计数的原始和无法证明全员到齐，例如预期 `[1, 1]` 时，`[2, 0]` 的和也为 2。
- 分组互不重叠并完整覆盖本轮生产者。用于聚合的暂存缓冲由对应消费者管理，其生命周期覆盖全部读取。
- 就绪位的发布和观察遵循目标平台的数据可见性合同。观察到状态后还须满足读取相应数据所要求的完成与可见性条件。

## 4. 泛化条件

- 每个 worker 已拥有一组明确归属的完成状态，目标加载重载能读出这些槽，并在同轮以向量比较和归约替代逐项判定。
- 状态不对应同轮、状态值含义不统一或加载对齐和尾项越出可访问窗口时，保留原判定。

[A3 完成位聚合](../../../operators/aclnn/transformer/mc2/distribute_barrier.md)和 [950 完成位聚合](../../../operators/aclnn/transformer/mc2/distribute_barrier_950.md)是同轮就绪判定的实现例证。检查各路径的状态值、步距以及 MTE2、Vector、Scalar 间的可见性。

## 5. 实施步骤

1. 绑定当前基线、采集和源码位置，确认实际原因与本策略核心动作对应。
2. 将本策略核心动作映射到目标代码/API：在既定状态归属内仅改聚集和聚合判定；不同时重新分核或减少全核同步。
3. 仅实现本条和保证正确性必需的联动，固定其他独立开关；保留原路径用于对照和回退。
4. 在边界 case 上验证覆盖、精度与生命周期，再采集直接观测量：scalar_instruction_share, load_store_count, kernel_duration；这些观测量需结合具体改法选择，不能只报总时。
5. 使用同一正式口径比较目标耗时与噪声，逐项记录实现偏差、未知项和回退；组合试验另立记录。

## 6. LLM 前置问题

A3 和 950 的每槽有效字段、步距及比较阈值分别是什么？尾组如何屏蔽？按同等工作量对照 Scalar 轮询与向量归约耗时。

## 7. 验收标准

覆盖慢生产者、跨轮错位、少一项、重复项和槽复用。对照逐项等待的结果后，比较标量指令数、轮询负担和端到端耗时。

这些验证须在目标设备和 SDK 上完成。证据缺失、正确性不通过或端到端无收益时，保留原路径。

## 检索卡（短卡）

动作：在原轮询分区内向量化读取与比较。
适用：适用范围以分层 Barrier 内 0/1 完成位归一化后聚合为例。
限制：按生产者比较当前轮次，再统计归一化完成位。
范围：状态轮询内循环的组内向量读取和就绪归并。
检索词：status_poll_vector_aggregation、scalar_work_reduction、scalar_overhead、scalar_instruction_share、load_store_count、kernel_duration。
机会：采集定位到 scalar_overhead 位于关键路径，且可通过 scalar_instruction_share、load_store_count、kernel_duration 直接验证改善。
代价：全核同步必须放在所有分组都就绪之后，提前同步会读到未就绪状态。
