---
type: Optimization
title: "跨迭代前移与向量段无依赖的矩阵计算段，按轮预载掩盖变长向量"
description: "把依赖图允许的下一轮 Cube 计算前移，覆盖向量阶段暴露的 Cube 空闲。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/cross_iteration_cube_stage_hoist/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：跨迭代前移与向量段无依赖的矩阵计算段，按轮预载掩盖变长向量

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/cross_iteration_cube_stage_hoist.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

流水形如「矩阵段甲 → 向量段 → 矩阵段乙」，其中乙依赖向量的结果。当向量段变长、耗时超过甲时，甲与乙之间出现矩阵单元的空隙——这就是掩盖失败。

可用的杠杆是跨迭代：下一轮的矩阵段甲与当前轮的向量段之间**没有数据依赖**，因此可以把下一轮的甲前移，用两轮甲掩盖一轮向量；仍不够就继续加轮，推广为多轮预载：外层按预载轮数分组，组内先补算上一组未完成的向量后段、再做参数计算与矩阵段甲，组后统一做向量前段与矩阵段乙，尾部单独收尾（补齐所有未完成的向量后段）。

一个附带口径：单次跨核等待有固定的、不可消除的开销（半微秒到一微秒量级，由标量侧执行），只能靠合并计算减少等待次数，不能靠优化等待本身。

## 2. 性能问题模式

Cube 在等待本轮向量阶段时出现空泡，且下一轮前段的输入已就绪。用 Cube、Vector 双视角定位空泡，排除供数或跨核握手造成的阻塞。

## 3. 正确性红线

核对前移计算与跨越的全部操作的读写依赖、别名、资源和同步方向，包括生产发布与最后读者后的回收。按真实在途值、对齐和多缓冲份数核算峰值，而非按阶段耗时比直接求槽数。保持计算次序与精度合同，修正首轮、尾轮和不足一组的收束，空轮不得等待未发信号。

## 4. 泛化条件

Cube 与 Vector 交错、向量阶段留下空泡，且后续计算真正独立。

## 5. 实施步骤

标出当前向量段与下一轮 Cube 前段的依赖及在途缓冲；仅前移一轮，补齐序幕和排空。

## 6. LLM 前置问题

下一轮前段的输入何时就绪？移动后是否复用了尚未被最后读者释放的槽？

## 7. 验收标准

从提前一轮开始，固定向量段拆分、搬运与计算算术，对照 Cube 空泡、两侧等待、带宽和总耗时。用短循环、长循环、最后不足组、异步复用压力覆盖地址与输出。若新增供数争用、写前覆盖、精度变化或收益不稳定，恢复原轮次执行序。

## 检索卡（短卡）

动作：前移已就绪的下一轮 Cube 前段，填补当前轮的 Cube 空泡。
适用：Cube 与 Vector 交错、向量阶段留下空泡，且后续计算真正独立。
限制：核对读写别名、同步方向、峰值容量和首尾收束。
范围：跨轮计算顺序，固定加载策略和向量拆分。
检索词：cross_iteration_cube_stage_hoist、Cube 空泡、跨迭代依赖、预执行。
机会：前移后能降低可观测的 Cube 空闲。
代价：增加在途累加器和槽占用，可能加重供数竞争。
