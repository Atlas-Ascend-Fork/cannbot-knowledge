---
type: Optimization
title: "独立小批矩阵拼成较大矩阵工作块，再提取有效批结果"
description: "拼接独立小批的矩阵输入，只提取对应批块，并把跨批无效结果计入成本。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.precision, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/independent_batch_matrix_merge/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：独立小批矩阵拼成较大矩阵工作块，再提取有效批结果

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/independent_batch_matrix_merge.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

多个独立小矩阵乘的单次矩阵指令利用率低时，将各批输入按可证明的块几何拼接成较大的矩阵操作，从合并输出中仅取对应批的有效子块。通用构造可沿 A 的行与 B 的列拼接，产生包含批间交叉乘积的结果，再取对角批子块；交叉区域是不需要的额外计算，必须计入代价。与 [broadcast_batch_fold_into_m（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/broadcast_batch_fold_into_m/strategy.md) 的共享操作数折轴不同，本条允许两侧均随批变化；与逐批计算的 IterBatch 不同，本条改变一次矩阵计算的几何。

## 2. 性能问题模式

批数较多且单批矩阵过小，矩阵指令启动与小搬运占比高、有效阵列利用率低。合并后可能减少指令数，但也可能因交叉乘积与填充明显浪费计算。

## 3. 正确性红线

- 推导每个批输入、结果子块和原输出的映射，不能将跨批乘积误当目标结果或沿 K 错误混加。
- 转置、广播、stride、尾批以及 Bias 的批归属均保留；无独立性证明不得合并。
- 只写合法批子块；交叉区域不能覆盖其他输出，矩阵和搬出接口限制单独检查。
- 各有效对角块保持各批原 K 域、累加与 Bias，布局填充不参与有效结果。无效交叉块不得进入量化统计、归约或写回。实际结果缓冲需包含指令会生成的整个区域。

## 4. 泛化条件

通用的批任务几何改写，不要求某代专属指令。合并数由有效计算比例、片上结果容量、输入布局和搬出接口共同确定。适合启动成本主导的小批矩阵；不适合交叉区域开销过大、结果缓冲不足或提取成本高于原逐批路径。

## 5. 实施步骤

1. 若各批 K 相同，将 A 按行、B 按列拼接，输出 (i,j) 块为 A_i B_j，只提取 (i,i)。不同 K 的情况须明确合法填充和原数值合同，否则分开执行。
2. 按目标粒度推导合并数、填充及片上容量。
3. 用目标支持的输出提取实现还原批结果。
4. 扫描批数和单批形状，对比 packing、无效交叉算量、提取及完整耗时。核对结果缓冲、尾批以及重复运行；无稳定收益或精度/容量不符时恢复逐批执行。

## 6. LLM 前置问题

两侧是否都随批变化？交叉区域多算多少？合并结果是否放得下？如何提取每批有效结果？尾批、转置和 Bias 怎么映射？

## 7. 验收标准

逐批输出正确且无跨批污染；同时报告有效计算占比、矩阵指令数、提取成本与总时间。只有减少指令数而总耗时不降时回退。

## 检索卡（短卡）

动作：沿 M 拼 A、沿 N 拼 B，只搬出对应批的对角子块。
适用：多个独立小批 K 合同兼容且逐批指令启动占比高。
限制：交叉结果不得影响输出或统计；保持每批 K、Bias、stride 和尾批。
范围：一次矩阵运算的几何组织。
检索词：independent_batch_matrix_merge、独立批、对角提取、Cube、交叉乘积。
机会：合并能将小矩阵指令启动和搬运摊薄。
代价：额外交叉乘加、结果槽和拆块搬出可能抵消收益。
