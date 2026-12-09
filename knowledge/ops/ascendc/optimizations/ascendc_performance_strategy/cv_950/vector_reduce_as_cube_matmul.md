---
type: Optimization
title: "把向量侧的轴向归约改写成与常量矩阵的一次矩阵乘"
description: "当向量侧长轴求和或均值成为瓶颈且 Cube 有余量时，用常量列向量完成轴向归约。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.programming_model.execution_unit.vector, topic.precision, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/vector_reduce_as_cube_matmul/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：把向量侧的轴向归约改写成与常量矩阵的一次矩阵乘

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/vector_reduce_as_cube_matmul.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

先用剖析确认长轴求和或均值占主要耗时、Cube 有可用吞吐，且输入可按矩阵乘的归约维组织。将每行作为矩阵的一行，与长度为有效归约长度 K 的常量列向量相乘。求和的系数全为 1。求均值可先求和再除以 K，或在数值合同允许时使用系数 1/K。

原输入乘固定矩阵是线性变换。平方和先对元素平方再归约，或使用依赖输入的第二个乘数，需作为独立路径验证。

## 2. 性能问题模式

向量长轴求和或均值位于关键路径，且 Cube 尚有可用吞吐。分别测归约、格式转换和结果提取，避免只比较单段计算。

## 3. 正确性红线

- K 按语义上的有效元素计数，填充项贡献为零；掩蔽或行长不同的情况分别确定分母。空归约沿用原算子处理。
- 核对输入、系数及累加类型，覆盖 1/K 的舍入、溢出、累加顺序和特殊值。要求原有除法或累加顺序的场景保留对应路径。
- 将布局转换、冗余列和输出提取一起计入片上容量和耗时。

## 4. 泛化条件

适用范围限于目标 Mmad 和输出重载支持的求和或均值候选。保留真实 K、分母、尾段及精度合同；对照 Cube 启动和额外搬运成本。参见[Mmad 归约维和类型合同](../../../apis/simd_api/basic_api/cube_compute_isasi/mmad_compute/mmad.md)和[Cube 输出路径](../../../apis/simd_api/basic_api/cube_compute_isasi/cube_compute_store/fixpipe_l0_c_to_gm.md)。

适用于归约系数与输入数据无关的求和或均值，且目标矩阵路径支持输入类型、布局和精度合同。归约轴太短、布局转换过重或 Cube 已是瓶颈时保留向量归约。

## 5. 实施步骤

1. 先量出向量归约耗时和 Cube 的可用吞吐，确定每行有效 K 与掩蔽规则。
2. 用长度为 K 的常量列向量计算行和。均值按原合同决定最后除以 K 或使用系数 1/K。
3. 核算矩阵粒度、填充、累加类型和有效输出提取。用小矩阵和目标长轴完成同口径对照。

## 6. LLM 前置问题

矩阵单元与向量单元的实测吞吐比是多少？归约轴长度对矩阵粒度的冗余倍数是多少（吞吐比能否覆盖）？归约轴能否在片上组织成归约维？结果后处理能否批量取出？精度是否允许降精度承载？

## 7. 验收标准

用已知小矩阵逐行核对求和与均值，覆盖带填充和有效长度不同的行，再按算子容差验证长轴。对照归约耗时、Cube 占用及端到端耗时，计入额外搬运和提取成本。

这些验证须在目标设备和 SDK 上完成。证据缺失、正确性不通过或端到端无收益时，保留原路径。

## 检索卡（短卡）

动作：用常量列向量承载可等价的行求和或均值。
适用：目标 Mmad 和输出重载支持的求和或均值候选。
限制：分母、精度和尾长按算子合同，平方和须先平方或使用独立乘积路径。
范围：轴向归约到 Cube 矩阵乘的布局映射和部分和处理。
检索词：vector_reduce_as_cube_matmul、equivalence_rewrite、vector_bound、stage_time_share、performance_step_change、scalar_instruction_share、padding_or_tail_ratio。
机会：归约段耗时占比远高于其数据量占比。
代价：降精度承载的常量矩阵要评估累计误差与溢出。
