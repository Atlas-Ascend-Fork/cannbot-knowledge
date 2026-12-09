---
type: Optimization
title: "中间量可选时提供保存复用与分块重算两条等价路径"
description: "中间量可选且输入可重放时，对照保存复用与分块重算的时间和峰值占用。"
tags: [task.optimization, topic.implementation.pipeline, topic.tiling, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/optional_intermediate_recompute_path/strategy.md
  role: supporting
created_at: "2026-12-02T06:22:00Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：中间量可选时提供保存复用与分块重算两条等价路径

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/optional_intermediate_recompute_path.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

后续阶段需要的中间量若可由仍可用的原输入和小统计状态重建，可在保存并复用完整中间张量与分块重算之间选择。前者少计算、后者减少持久存储与中间读写；重算块消费完即释放，不要求整个中间量同时驻留。该策略关注计算与存储取舍，区别于仅复用已经死亡片上槽的 [onchip_buffer_liveness_reuse（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/onchip_buffer_liveness_reuse/strategy.md)。

## 2. 性能问题模式

完整中间量占用峰值存储或拖慢跨阶段读写；输入可重新访问，重建计算成本可接受。记录两条路径的峰值存储、读写字节、重算 FLOPs、阶段及总耗时。

## 3. 正确性红线

- 重算所需原输入、参数与统计状态必须存活且未被就地更新，版本与第一次计算一致。
- 随机、状态性或非确定性步骤需保存可重放状态并验证契约，不能默认为纯函数。
- 若中间量是对外必需输出或另有消费者，不得擅自丢弃。
- 复用与重算两条路径满足相同数值、掩码、空块、全 masked、NaN/Inf 及梯度语义；必要时保留原精度或回退。
- 所有重算工作区及预热排空都计入容量和时间，不能只统计被删张量。

## 4. 泛化条件

适用范围以 Softmax 的全载与分块重算路径为例。输入在重算期间保持有效，按相同数值合同核对尾块、特殊值和累加精度。参见[保存与重算的路径](../../../operators/direct/nn/activation/softmax_950.md)。

通用的分块重算机制，不依赖专属硬件。选择可由显式可选输入或经验证成本模型决定；案例中的可选输入分流不等于自动探测显存。输入不可重放、重算过重或原中间量已低成本驻留时不适用。

## 5. 实施步骤

1. 证明中间量可由保留输入和状态重建。
2. 区分中间量缺省和传入数据无效；前者才可按合同派发重算。已有中间量须核对形状、版本、布局和生产完成。
3. 选取容量合法的重算块，等消费完成后释放。不会重放或容量不足时继续使用可用的原保存路径；缺省且无合法路径时由接口返回不支持。
4. 对比两条路径全部工作区、额外计算及总时间。
5. 回归输入就地更新、可选输入和特殊值边界。

## 6. LLM 前置问题

哪些输入和状态足够重建？它们是否仍存活且未更新？中间量是否对外必需？重算增加多少计算、减少多少真实存储？接口如何选择路径？

## 7. 验收标准

复用和重算路径在约定容差与确定性规则下等价；峰值存储下降，时间收益或代价分列报告。只省空间而未加速时明确标记，不能声称 kernel 性能提升。

## 检索卡（短卡）

动作：可选中间量缺省时按相同输入和状态分块重算。
适用：中间量可重建，保存流量或峰值存储明显。
限制：输入版本、随机状态、精度和梯度合同可重放；必需输出不能省。
范围：保存复用与重算的内部派发。
检索词：optional_intermediate_recompute_path、中间量、重算、可选输入、workspace。
机会：减少常驻峰值或中间读写。
代价：额外计算、状态保存、临时缓冲与首尾开销。
