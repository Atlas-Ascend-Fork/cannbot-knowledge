---
type: Optimization
title: "全部状态就绪后合并重复全核同步"
description: "仅合并已证明可推迟到全部就绪后的全核同步；保留判定与轮询归属。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/status_ready_global_sync_coalescing/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：全部状态就绪后合并重复全核同步

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/status_poll_partition_vector_digest.md#L43)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

仅合并已证明可推迟到全部就绪后的全核同步；保留判定与轮询归属。

## 2. 性能问题模式

本策略对应的候选瓶颈模式：sync_overhead, handoff_overhead。这些是来源覆盖的候选症状，不证明当前原因成立。先用当前采集产物定位对应的源码位置；若症状来自其他独立原因，按实际原因选择策略。

## 3. 正确性红线

- 列出每个拟移动或删除的屏障涵盖的生产、消费和槽复用依赖。只有中间阶段无消费者，且剩余屏障或事件覆盖全部依赖时，才可将屏障合并到全员就绪之后。
- 保留分组与轮询方法。各参与者的状态须符合[当前轮次的就绪与可见性合同](../cv_950/status_poll_vector_aggregation.md)。
- 所有需要参加剩余屏障的核必须以相同次序到达。分支、空任务或尾段不能跳过共同屏障，也不能在等待中形成跨组环依赖。

## 4. 泛化条件

- 轮次就绪边与现有屏障保护相同的生产者、消费者和可见性，且各参与核能以同序进入剩余屏障。
- 空参与者会跳过屏障，或待合并的屏障另有地址、顺序、轮次保护时，保留原位置。

## 5. 实施步骤

1. 绑定当前基线、采集和源码位置，确认实际原因与本策略核心动作对应。
2. 将本策略核心动作映射到目标代码/API：仅合并已证明可推迟到全部就绪后的全核同步；保留判定与轮询归属。
3. 仅实现本条和保证正确性必需的联动，固定其他独立开关；保留原路径用于对照和回退。
4. 在边界 case 上验证覆盖、精度与生命周期，再采集直接观测量：sync_count, sync_wait_time, kernel_duration；这些观测量需结合具体改法选择，不能只报总时。
5. 使用同一正式口径比较目标耗时与噪声，逐项记录实现偏差、未知项和回退；组合试验另立记录。

## 6. LLM 前置问题

两个等待各保护哪些写入？哪些核可能空任务或提前退出？连续两轮的槽复用和未完成状态如何验证？

## 7. 验收标准

固定轮询归属与判断，单独改变屏障位置和次数。覆盖有无中间消费者、生产者不等速、空组及连续尾轮，核对数据可见性与回收次序，再对照屏障次数、等待时间与总耗时。

这些验证须在目标设备和 SDK 上完成。证据缺失、正确性不通过或端到端无收益时，保留原路径。

## 检索卡（短卡）

动作：在等价完成边已覆盖依赖时合并重复屏障。
适用：中间阶段没有消费者且可验证剩余屏障覆盖原依赖。
限制：按同一轮次确认全员就绪，所有参与者以同一顺序进入剩余屏障。
范围：状态轮询完成到后续消费之间的全核同步。
检索词：status_ready_global_sync_coalescing、sync_amortization、sync_overhead、handoff_overhead、sync_count、sync_wait_time、kernel_duration。
机会：采集定位到 sync_overhead、handoff_overhead 位于关键路径，且可通过 sync_count、sync_wait_time、kernel_duration 直接验证改善。
代价：逐道核对完成边、槽复用和参与者。
