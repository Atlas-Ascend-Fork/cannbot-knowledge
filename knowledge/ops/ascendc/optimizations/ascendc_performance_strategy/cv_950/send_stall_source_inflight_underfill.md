---
type: Optimization
title: "计数与标志解耦发送等待以减少在飞节奏空置"
description: "仅解耦计数与标志的发送/等待；保持发送深度和错位调度。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/send_stall_source_inflight_underfill/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：计数与标志解耦发送等待以减少在飞节奏空置

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/send_stall_source_inflight_underfill.md#L44)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅解耦计数与标志的发送/等待；保持发送深度和错位调度。

## 2. 性能问题模式

本策略对应的候选瓶颈模式：backpressure, pipeline_bubble。这些是来源覆盖的候选症状，不证明当前原因成立。先用当前采集产物定位对应的源码位置；若症状来自其他独立原因，按实际原因选择策略。

## 3. 正确性红线

- 分别识别发射额度与数据完成通知，保留同轮计数配对、槽容量及回收协议。


## 4. 泛化条件

- 时间线显示可发请求因等待另一类通知而滞留，实际在途量低于槽或协议额度。
- 计数额度或数据完成标志本身是发射的前置条件时，不将该等待解耦。

## 5. 实施步骤

1. 绑定当前基线、采集和源码位置，确认实际原因与本策略核心动作对应。
2. 将本策略核心动作映射到目标代码/API：仅解耦计数与标志的发送/等待；保持发送深度和错位调度。
3. 仅实现本条和保证正确性必需的联动，固定其他独立开关；保留原路径用于对照和回退。
4. 在边界 case 上验证覆盖、精度与生命周期，再采集直接观测量：inflight_depth, pipe_idle_time, kernel_duration；这些观测量需结合具体改法选择，不能只报总时。
5. 使用同一正式口径比较目标耗时与噪声，逐项记录实现偏差、未知项和回退；组合试验另立记录。

## 6. LLM 前置问题

当前停顿由计数、完成通知还是下游排空造成？拆开等待后，消费者仍怎样证明读到同一轮的数据？计数回绕和尾轮如何配对？

## 7. 验收标准

固定输入、设备与工具链，只切换本卡动作做基线对照；直接观测 `inflight_depth, pipe_idle_time, kernel_duration`（对应瓶颈 `backpressure, pipeline_bubble`）及端到端耗时，并验证尾块、边界 shape 与数值精度无回归。

该策略来自机制文档先验，来源于源库实际算子优化案例整理，迁移到新算子时须按正文边界复核；若直接指标未改善或任一正确性/精度项不通过，应回退基线。源库硬件分类不等于本卡已验证的平台。

## 检索卡（短卡）

动作：仅解耦计数与标志的发送/等待；保持发送深度和错位调度。
适用：时间线显示可发请求因等待另一类通知而滞留，实际在途量低于槽或协议额度。
限制：分别识别发射额度与数据完成通知，保留同轮计数配对、槽容量及回收协议。
范围：发送侧的标志等待、计数配额和在途请求供给。
检索词：send_stall_source_inflight_underfill、producer_consumer_decoupling、backpressure、pipeline_bubble、inflight_depth、pipe_idle_time、kernel_duration。
机会：采集定位到 backpressure、pipeline_bubble 位于关键路径，且可通过 inflight_depth、pipe_idle_time、kernel_duration 直接验证改善。
代价：拆分通知会增加状态管理，并可能延长尾部等待，确认实际在途请求增加且配对不变。
