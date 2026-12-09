---
type: Optimization
title: "MDL 矩阵乘提前预加载下一 M/N 面板"
description: "K 全载且对应方向开启双缓冲时，在 MTE2 间隙内预加载同一 Matmul 的下一 M/N 面板。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.programming_model.execution_unit.vector, topic.tiling, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/matmul_mn_mte2_early_preload/strategy.md
  role: supporting
created_at: "2026-12-07T02:36:47Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：MDL 矩阵乘提前预加载下一 M/N 面板

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/matmul_mn_mte2_early_preload.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

同一 Matmul 沿 M 或 N 推进时，下一面板的地址与有效范围已知，且对应方向有可用的 L1 槽。在当前面板计算期间发起下一面板的 MTE2 搬入，可缩短下一次计算前的供数等待。

## 2. 性能问题模式

以时间线确认下个 M/N 面板晚到造成计算空泡，同时确认 MTE2 在此前有可用间隙。检查空泡是否来自 MTE1、Cube 或下游反压。只测预加载开关，固定块形、分核和有效工作量。

## 3. 正确性红线

- 高阶路径按 [MatmulConfig 的 MDL 模板](../../../apis/simd_api/adv_api/cube_compute/matmul_kernel/matmul_config.md) 使用 `doMTE2Preload`。值 `1` 预加载 M 方向，值 `2` 预加载 N 方向。两方向均要求 K 全载及预载方向开启双缓冲。按目标 SDK 的实际 Tiling 字段核对，M 方向使用 `stepKa`，N 方向使用 `stepKb`。
- 目标槽已完成上一次消费后才能覆写，下一轮在搬入完成并可见后才能读。保持原累加次序及槽元数据的代际配对。
- 按下一面板自身坐标、布局、转置与有效长度计算源地址、容量和填充。末轮没有下一面板时不发起请求。独立的手写预载路径按自身搬运、事件与容量合同验证。

## 4. 泛化条件

适用于下一面板可提前寻址、有合法空闲槽、MTE2 存在可利用间隙的 M/N 分块。跨两级 Matmul 的预加载见[跨级操作数预载](chained_matmul_next_stage_operand_preload.md)。增加流式 K 阶段缓冲深度见[预取深度选择](prefetch_depth_adaptive.md)。

## 5. 实施步骤

1. 确认 M 或 N 哪个方向存在供数空泡，核对该方向的 K 全载、双缓冲和 L1 峰值预算。
2. 保持基线 Tiling、计算与输出语义，用 MDL 对照该方向的预加载开关。逐轮核对实际面板、槽号、发布和归还。
3. 检查 M/N 尾块、末轮、仅一轮与多轮槽复用。容量或合法性条件不满足时沿用原配置。

## 6. LLM 前置问题

哪个方向的面板晚到？对应的 K 全载和双缓冲如何由 Tiling 保证？下一面板的有效长度何时已知？现有事件能否覆盖末读和下一次首读？

## 7. 验收标准

在相同设备、SDK、形状和工作量下对照开关。先核对有效地址、精度和槽复用，再比较下一面板就绪时点、MTE2 空隙、计算等待及 kernel 耗时。覆盖两个方向各自的尾部与单轮回退。正确性未过或端到端收益不稳定时关闭预加载。

## 检索卡（短卡）

动作：用 MDL 的 `doMTE2Preload` 提前发起下一 M/N 面板的搬入。
适用：K 全载、预载方向双缓冲且 MTE2 有可利用间隙。
限制：核对目标 Tiling、L1 容量、最后读者完成和下一面板的有效范围。
范围：同一 Matmul 的 M/N 面板搬运时序。
检索词：matmul_mn_mte2_early_preload、MDL、doMTE2Preload、MTE2、K 全载、双缓冲。
机会：减少下一 M/N 面板晚到产生的计算等待。
代价：阶段槽和元数据的活跃期增大，收益受剩余 L1 容量与 MTE2 间隙限制。
