---
type: Optimization
title: "循环内多次写在末次完成后合并通知"
description: "消费者只需一批最终可见状态时合并跨核通知，保持等待点和槽回收合同。"
tags: [task.optimization, topic.implementation.pipeline, topic.implementation.synchronization]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/crosscore_notification_loop_batching/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：循环内多次写在末次完成后合并通知

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/crosscore_sync_loop_depth_placement.md#L43)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅在消费者不读中间状态时把通知合并到循环结束；保持等待位置与计算分组。

本次只评估该主干预的直接作用；布局、容量、尾块、所有权与必需同步的联动是正确性义务，不另计独立收益。独立的其他独立优化不得默认同时启用，也不继承原组合的历史收益。

## 2. 性能问题模式

基线每轮发跨核通知，而消费者只在整批产出后读取。用源码证明等待处可按批语义配对，且中间通知不承担逐轮释放、限流或错误传播。同步计数和等待耗时必须可测。

## 3. 正确性红线

生产者保留所有有效迭代的写入，确认目标原语在末次写后发布整批；消费者在原等待点取得可见性。按组同步重新验证通知计数与代际配对，确认静态或运行期实际迭代数、空组及提前退出规则；未知情况下保留逐轮握手。不得延迟会解除生产者反向等待的通知。缓冲容量按整批同时存活、计数器上限及跨轮复用核对。

## 4. 泛化条件

适用范围限于目标产品支持且参与集合匹配的 CrossCoreSetFlag/WaitFlag MIX 核内或核间模式。消费者只在批完成后读取，且计数上限和尾批配对须随实际模式校核。参见[发布模式](../../../apis/simd_api/basic_api/sync_control/inter_core_sync/cross_core_set_flag_isasi.md)和[等待模式](../../../apis/simd_api/basic_api/sync_control/inter_core_sync/cross_core_wait_flag_isasi.md)。

## 5. 实施步骤

核对每轮通知的用途和等待计数；保留每轮写入，在末次有效写后按批发布并同步修改配对。

## 6. LLM 前置问题

中间通知是否负责反向限流或释放？空组下由谁推进代际？

## 7. 验收标准

固定等待点、计算和数据布局，只比较通知粒度。覆盖空批、尾批、不同核迭代数和跨回绕边界，检查无早读、少读、重复读、卡死或输出回归。记录通知数、等待时长、峰值占用和端到端时间；失败时恢复逐轮通知与配对。

## 检索卡（短卡）

动作：末次有效写之后按整批发布，保留消费等待位置。
适用：目标产品支持且参与集合匹配的 CrossCoreSetFlag/WaitFlag MIX 核内或核间模式。
限制：动态尾批、计数容量、可见性和前后代配对须已证明。
范围：通知粒度，保持等待点。
检索词：crosscore_notification_loop_batching、批通知、等待计数、release。
机会：重复通知位于关键路径且消费者只取整批。
代价：提高同时存活和首批可用时延，可能增大反向压力。
