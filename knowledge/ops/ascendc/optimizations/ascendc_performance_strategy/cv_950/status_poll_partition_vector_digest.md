---
type: Optimization
title: "状态集合按核划分以分摊轮询工作"
description: "仅划分状态位轮询归属；保持每组原来的标量判定及同步协议。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.tiling, topic.implementation.synchronization]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/status_poll_partition_vector_digest/strategy.md
  role: supporting
- resource: cann-ops-raw/ascendc/ops-transformer/be33d95bb755cedec3108f70805c1874d1792540/mc2/distribute_barrier/op_kernel/distribute_barrier.h
  role: implementation
- resource: cann-ops-raw/ascendc/ops-transformer/be33d95bb755cedec3108f70805c1874d1792540/mc2/distribute_barrier_extend/op_kernel/distribute_barrier_extend.cpp
  role: implementation
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：状态集合按核划分以分摊轮询工作

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档，正文保留 A3 的 DistributeBarrier 实现供对照。应用时以目标版本的状态布局和同步约束为准。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/status_poll_partition_vector_digest.md#L41)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

仅划分状态位轮询归属；保持每组原来的标量判定及同步协议。

## 2. 性能问题模式

本策略对应的候选瓶颈模式：core_underutilization, task_imbalance, tail_core_idle。这些是来源覆盖的候选症状，不证明当前原因成立。先用当前采集产物定位对应的源码位置；若症状来自其他独立原因，按实际原因选择策略。

## 3. 正确性红线

- 按发信方划分互不重叠的轮询集合，每轮完整覆盖所有参与者。保持各组原状态判断、通知归属和同步次数。
- 所有组按同一轮次解释状态，遵守[组内状态向量聚合的就绪合同](status_poll_vector_aggregation.md)中的轮次与可见性条件。只有实际修改组内判断时才做聚合实验。
- 处理空组及参与者数量变化。空组不应等待不存在的发送者，也不得提前代替其他组宣告完成。

## 4. 泛化条件

- 状态槽可按当前轮的目标 rank 区间分给独立 worker，且协调者可根据实际参与数汇总完成。
- 槽不可明确归属、同一状态需由多个无协调的写者更新，或空 worker 的完成语义不明时保留原方案。

[A3 轮询分区](../../../operators/aclnn/transformer/mc2/distribute_barrier.md)和 [950 轮询分区](../../../operators/aclnn/transformer/mc2/distribute_barrier_950.md)展示两种 DistributeBarrier 实现。按目标版本核对有效 worker 数、空任务与阶段可见性。

## 5. 实施步骤

1. 绑定当前基线、采集和源码位置，确认实际原因与本策略核心动作对应。
2. 将本策略核心动作映射到目标代码/API：仅划分状态位轮询归属；保持每组原来的标量判定及同步协议。
3. 仅实现本条和保证正确性必需的联动，固定其他独立开关；保留原路径用于对照和回退。
4. 在边界 case 上验证覆盖、精度与生命周期，再采集直接观测量：core_load_imbalance, effective_core_count, tail_idle_time, kernel_duration；这些观测量需结合具体改法选择，不能只报总时。
5. 使用同一正式口径比较目标耗时与噪声，逐项记录实现偏差、未知项和回退；组合试验另立记录。

## 6. LLM 前置问题

区间是否无重叠且覆盖有效 rank？协调核实际等待多少非空 worker？清零、发布和下一轮复用的次序怎样验证？

## 7. 验收标准

固定状态协议，只变更轮询归属。覆盖不同组长度、空组、慢生产者和多轮槽复用。比较各核轮询时间、尾核等待和总耗时。

这些验证须在目标设备和 SDK 上完成。证据缺失、正确性不通过或端到端无收益时，保留原路径。

## 检索卡（短卡）

动作：只调整状态轮询归属。
适用：适用范围以分层 Barrier 的 rank 状态按工作核划分为例。
限制：保持组内判定和可见性，空组不代替其他组完成。
范围：多核状态轮询的检查责任与状态摘要。
检索词：status_poll_partition_vector_digest、work_partition_balancing、core_underutilization、task_imbalance、tail_core_idle、core_load_imbalance、effective_core_count、tail_idle_time、kernel_duration。
机会：采集定位到 core_underutilization、task_imbalance、tail_core_idle 位于关键路径，且可通过 core_load_imbalance、effective_core_count、tail_idle_time、kernel_duration 直接验证改善。
代价：全核同步必须放在所有分组都就绪之后，提前同步会读到未就绪状态。
