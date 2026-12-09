---
type: Optimization
title: "以带步长非连续视图保住粗粒度任务"
description: "输出落位与计算粒度之间存在冲突：下游要求结果写在某个大缓冲的特定位置上，这些位置彼此不连续；最直接的做法是把它们拆成许多连续小块、逐块计算。但块一小，矩阵计算单元的固定开销（装载、排空）占比上升，单块效率显著膨胀，任务数又变得分核不友好——膨胀损失很容易超过拆块带来的便利。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.tiling]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/strided_view_coarse_task/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：以带步长非连续视图保住粗粒度任务

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/strided_view_coarse_task.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

输出落位与计算粒度之间存在冲突：下游要求结果写在某个大缓冲的特定位置上，这些位置彼此不连续；最直接的做法是把它们拆成许多连续小块、逐块计算。但块一小，矩阵计算单元的固定开销（装载、排空）占比上升，单块效率显著膨胀，任务数又变得分核不友好——膨胀损失很容易超过拆块带来的便利。

换个方向：不改计算粒度，改访问方式。让矩阵乘直接以带步长与偏移的非连续视图读写，一次算完多块。kernel 内由「小块长度 + 总长度」推出各块的偏移，偏移本身作为模板参数传下去，无需为每块单独调度。

## 2. 性能问题模式

输出落位要求导致块被切得很小，任务数远多于核数，单块的有效计算时间与固定开销同阶；剖析显示矩阵计算单元利用率低、膨胀比高，而拆块并没有带来预期的并行收益。仅看到块小不能直接归因：若矩阵乘实现不支持非连续视图，或下游布局可以改，则不必走这条。

## 3. 正确性红线

- 非连续视图的步长与偏移必须精确描述目标位置，越界与错位必须杜绝。
- 偏移推导须覆盖首块、尾块与单块退化情形，且与总长度的关系须显式核对。
- 下游对缓冲布局的要求固定时不得为性能改动它；本策略只改访问方式。
- 非连续读写不得改变数值结果，写回后须逐元素与连续小块方式比对。

## 4. 泛化条件

适用范围限于目标布局支持的规则正跨距和有效块。直接写入非重叠结果区，尾块、ABI 和原子写入条件按目标实现核对。参见[A3 带跨距输出块](../../../operators/aclnn/nn/matmul/transpose_batch_mat_mul.md)和[950 规则跨距搬出](../../../operators/aclnn/transformer/gmm/grouped_matmul_add_950.md)。

适用：矩阵乘实现支持非连续输入输出视图、下游布局不可改、拆块导致的膨胀损失确实存在。不适用：实现不支持非连续视图、下游布局可改（此时改布局更彻底），或块本来就足够大。

## 5. 实施步骤

1. 量出小块方式的膨胀比与每核任务数，确认膨胀损失超过拆块收益。
2. 确认矩阵乘实现支持非连续输入输出视图，并查清步长与偏移的表达方式。
3. 由小块长度与总长度推导偏移，把偏移作为模板参数传入。
4. 一次计算多块，核对写回位置与下游要求一致。
5. 固定其它条件做同口径 A/B，比较矩阵单元利用率、膨胀比、每核任务数与目标 kernel 时间。

## 6. LLM 前置问题

膨胀损失有多大、是否真的超过拆块收益？矩阵乘实现支持非连续视图吗？偏移如何由小块长度与总长度推出？首尾块与单块退化怎么处理？写回位置是否与下游要求一致？

## 7. 验收标准

写回位置逐元素正确、边界与退化情形通过；矩阵单元利用率与膨胀比改善、每核任务数下降，目标 kernel 同口径实测改善。若非连续访问的代价抵消了粒度收益，不保留。

## 检索卡（短卡）

动作：以带步长非连续视图保住粗粒度任务。
适用：目标布局支持的规则正跨距和有效块。
限制：非连续视图的步长与偏移必须精确描述目标位置，越界与错位必须杜绝。
范围：非连续张量视图的任务切分、物理步长与尾块。
检索词：strided_view_coarse_task、strided_access_handling、task_granularity_mismatch、strided_access_inefficiency、cube_utilization、instruction_count、work_unit_distribution。
机会：采集定位到 task_granularity_mismatch、strided_access_inefficiency 位于关键路径，且可通过 cube_utilization、instruction_count、work_unit_distribution 直接验证改善。
代价：偏移推导须覆盖首块、尾块与单块退化情形，且与总长度的关系须显式核对。
