---
type: Optimization
title: "就绪计算先于可能背压的搬运发射"
description: "仅把输入已就绪的当前计算发射移到可能阻塞的下一搬运之前；保持输出消费轮次。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/stage_issue_order_reschedule/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：就绪计算先于可能背压的搬运发射

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/stage_issue_order_reschedule.md#L14)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅把输入已就绪的当前计算发射移到可能阻塞的下一搬运之前；保持输出消费轮次。

## 2. 性能问题模式

本策略对应的候选瓶颈模式：dependency_stall, backpressure, pipeline_bubble。这些是来源覆盖的候选症状，不证明当前原因成立。先用当前采集产物定位对应的源码位置；若症状来自其他独立原因，按实际原因选择策略。

## 3. 正确性红线

- 每个缓冲槽的所有权必须可证明：生产者在写入前拥有槽，消费者在读取前槽已就绪，释放后不再被引用。
- 延后一拍消费时，输出槽不得在读取前被下一批覆盖；槽数/深度必须覆盖延后量。
- in-flight/pend/prefetch 元数据必须与物理槽一一对应；重排不能造成元数据与数据错配。
- 同步事件必须覆盖重排后的真实依赖，不能沿用旧顺序的同步假设。
- 单组逐位通过不足以证明多组/长跑的所有权正确；必须做所有权论证与压力回归。

## 4. 泛化条件

- 当前计算所需输入与槽已就绪，但源码先提交可能因下轮搬运资源不足而等待的操作。
- 下一搬运实际为本轮计算提供输入，或者调序会夺走仍在使用的槽时，保留原顺序。

按[投递队列与依赖](../../../guides/programming_guide/advanced_programming/hardware_implementation/basic_architecture.md)核对目标流水的可调整发射顺序和实际完成条件。

## 5. 实施步骤

1. 绑定当前基线、采集和源码位置，确认实际原因与本策略核心动作对应。
2. 将本策略核心动作映射到目标代码/API：仅把输入已就绪的当前计算发射移到可能阻塞的下一搬运之前；保持输出消费轮次。
3. 仅实现本条和保证正确性必需的联动，固定其他独立开关；保留原路径用于对照和回退。
4. 在边界 case 上验证覆盖、精度与生命周期，再采集直接观测量：dependency_stall_time, pipe_idle_time, kernel_duration；这些观测量需结合具体改法选择，不能只报总时。
5. 使用同一正式口径比较目标耗时与噪声，逐项记录实现偏差、未知项和回退；组合试验另立记录。

## 6. LLM 前置问题

本轮计算读取哪些缓冲？下一次搬入目的槽是谁持有？对照计算首发时刻、搬运阻塞和收尾。

## 7. 验收标准

固定输入、设备与工具链，只切换本卡动作做基线对照；直接观测 `dependency_stall_time, pipe_idle_time, kernel_duration`（对应瓶颈 `dependency_stall, backpressure, pipeline_bubble`）及端到端耗时，并验证尾块、边界 shape 与数值精度无回归。

该策略来自机制文档先验，来源于源库实际算子优化案例整理，迁移到新算子时须按正文边界复核；若直接指标未改善或任一正确性/精度项不通过，应回退基线。源库硬件分类不等于本卡已验证的平台。

## 检索卡（短卡）

动作：仅把输入已就绪的当前计算发射移到可能阻塞的下一搬运之前；保持输出消费轮次。
适用：目标流水中可合法调整下发顺序的部分依赖图。
限制：每个缓冲槽的所有权必须可证明：生产者在写入前拥有槽，消费者在读取前槽已就绪，释放后不再被引用。
范围：计算和搬运共享流水时的准备就绪顺序与发射背压。
检索词：stage_issue_order_reschedule、instruction_issue_scheduling、dependency_stall、backpressure、pipeline_bubble、dependency_stall_time、pipe_idle_time、kernel_duration。
机会：采集定位到 dependency_stall、backpressure、pipeline_bubble 位于关键路径，且可通过 dependency_stall_time、pipe_idle_time、kernel_duration 直接验证改善。
代价：同步事件必须覆盖重排后的真实依赖，不能沿用旧顺序的同步假设。
