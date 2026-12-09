---
type: Optimization
title: "分开核算流水队列项、同步计数和数据槽"
description: "分别核算各流水实际队列项、事件信用和数据缓冲，诊断并修复拥塞。"
tags: [task.optimization, topic.implementation.pipeline, topic.implementation.synchronization]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/pipe_queue_slot_budget/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：分开核算流水队列项、同步计数和数据槽

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/pipe_queue_slot_budget.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

按目标流水的在途项核算队列余量，验证拥塞来源。

## 2. 性能问题模式

已有预载或多缓冲时，上游等待入队、下游等待完成或消费滞后可能产生空泡。对齐时间线上的队列阻塞、指令完成和事件释放，不能仅凭断流推断哪种资源先耗尽。

## 3. 正确性红线

按目标工具链输出和 SDK 合同区分指令队列项、同步原语计数、数据槽容量，逐流水计算任一时刻已发射未退出的实际槽占用。带填充复制和同步在不同模式下可能占用不同队列，不能照搬两槽或六轮限制。保留必需同步，未消费的槽不能复用。

## 4. 泛化条件

预载或多缓冲引入可复现的入队等待。

## 5. 实施步骤

分别记账指令队列、事件计数与数据槽；定位最早阻塞的资源后仅调整合法的在途深度。

## 6. LLM 前置问题

当前先耗尽哪类槽位？慢消费者和部分尾批是否改变峰值？

## 7. 验收标准

确认生产过快或下游阻塞后，仅调整已证合法的在途深度；合并指令或加速消费另作对照。实测峰值占用、阻塞周期和 kernel 时间，覆盖空批、尾批及较慢消费者。证据不支持或出现正确性及性能回归时恢复原深度。

## 检索卡（短卡）

动作：按目标流水的在途项核算队列余量，验证拥塞来源。
适用：已明确指令投递、同步占槽与后端执行依赖的流水。
限制：队列项、事件信用和缓冲槽分别核算，保留必要依赖。
范围：固定计算组织时的在途深度。
检索词：pipe_queue_slot_budget、队列项、事件计数、在途槽、反压。
机会：调节过量预载可能缩短阻塞空泡。
代价：降低在途深度可能减少重叠。
