---
type: Optimization
title: "跨 tile 行归约按完整行所有权分配向量核"
description: "有完整行统计后按行独占派发后处理，保持原统计合并、发布与缓冲契约。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.tiling, topic.implementation.synchronization]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/a5/cross_core_epilogue_row_partition/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：跨 tile 行归约按完整行所有权分配向量核

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/cross_core_epilogue_row_partition.md#L18)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅改变完整行后处理的所有者与尾行分配；保留已有正确的统计合并算法和可见性协议。

本次只评估该主干预的直接作用；布局、容量、尾块、所有权与必需同步的联动是正确性义务，不另计独立收益。独立的其他独立优化不得默认同时启用，也不继承原组合的历史收益。

## 2. 性能问题模式

MatMul 产生跨 tile 的行统计，已有正确合并与可见性协议，但少数向量核承担大部分完整行后处理。仅在 profile 显示等待尾核且有足够独立完整行时尝试。目标 L0C2UB、跨核标志与 epilogue 接口须支持现有协议。

## 3. 正确性红线

按真实 M 规划互斥的行区间，尾行与空分片按同一张分配表处理。保持统计归约域为完整有效行宽，保留 max/sum 初值、合并顺序、特殊值语义和所有参与核的可见性。全部贡献到齐才允许归一化。共享槽到最后一个读者完成才回收，不把重分配当成修改在线 softmax 算法的机会。

## 4. 泛化条件

一行统计来自多个 tile，且向量行分配不均拖慢收尾。

## 5. 实施步骤

在已有统计合并协议后为每个完整行分配唯一消费者；用同一分配表覆盖尾行和空分片，保持生产侧与统计合并不变。

## 6. LLM 前置问题

哪些贡献必须到齐才能归一化？当前最慢向量核负责哪些完整行？

## 7. 验收标准

记录每核行数与实际工作量、核尾空闲、跨核等待和 kernel 时间。只切换后处理行归属，固定生产和统计合并。检查奇数行、短尾、空分片、全遮掩和 NaN/Inf（若合同规定）；按参考语义验收。归属无法互斥、标志配对不一致或净收益不稳定时恢复原映射。

## 检索卡（短卡）

动作：按完整行重新分配向量后处理，保留现有统计与交接。
适用：一行统计来自多个 tile，且向量行分配不均拖慢收尾。
限制：全贡献到齐、精度和发布契约保持；尾行不重漏。
范围：后处理行所有权。
检索词：cross_core_epilogue_row_partition、完整行、统计合并、尾核空闲。
机会：尾核等待对应少数核承担过多后处理。
代价：新所有者可能增加交接和等待；行数过少时无足够并行度。
