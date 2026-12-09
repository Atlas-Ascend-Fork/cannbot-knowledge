---
type: Optimization
title: "把固定置换变换改写为结构化矩阵乘"
description: "行内固定带符号置换的离散读写成为瓶颈时，评估用合法置换矩阵做整块计算的净收益。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.programming_model.execution_unit.vector, topic.tiling, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/discrete_permute_as_matmul/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：把固定置换变换改写为结构化矩阵乘

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/discrete_permute_as_matmul.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

固定置换的离散读写有明显开销且 Cube 有可用吞吐时，可为该变换构造固定的 0/±1 矩阵。按行向量右乘的约定，矩阵中的非零项把源坐标映射到唯一的目标坐标，并保留对应正负号。按行数扫描与原 gather/scatter 的性能交叉点。

## 2. 性能问题模式

剖析显示离散读写比例高、标量或向量侧的 gather/scatter 指令占比大、有效带宽远低于峰值，而每元素的实际计算量极小。仅看到 gather 多不能直接归因：若待处理行数很小，矩阵乘的固定开销会超过离散读写的损失，此时应保留原实现。

## 3. 正确性红线

- 真正的置换矩阵每行、每列恰好一个非零项，非零值为 ±1。例如 `[[1, 0], [1, 0]]` 虽每行均有一个非零项，仍会丢失一个坐标。
- 稠密乘加若执行零项，一项 `0 × NaN` 或 `0 × Inf` 可能污染原本应只搬移的输出。若输入合同允许特殊值，须用已证实跳过零项且满足数值合同的路径，或回退原置换。另核对 ±0、精度和类型转换。
- 片上容量和布局必须支持完整映射，分块时须覆盖所有依赖。计入填充、矩阵乘启动和额外写回。

## 4. 泛化条件

适用范围限于目标 Mmad 允许的浮点格式和可构造的固定带符号置换。按实际特殊值与符号零合同核对零系数乘加语义，超出精度边界时走原置换。参见[浮点 Mmad 类型合同](../../../apis/simd_api/basic_api/cube_compute_isasi/mmad_compute/mmad.md)和[写出格式](../../../apis/simd_api/basic_api/cube_compute_isasi/cube_compute_store/fixpipe_l0_c_to_gm.md)。

适用：变换是固定线性置换、变换矩阵可预构造、被重排维度较小、待处理行数足够大以摊薄矩阵乘成本、目标路径支持该类型与排布。不适用：置换依赖数据、行数很少、被重排维度大到无法整块驻留，或目标类型/排布不被矩阵乘路径支持。

## 5. 实施步骤

1. 写出变换的置换关系，确认它与数据无关，并构造对应的零与正负一稀疏矩阵。
2. 量出向量逐元素实现与矩阵乘实现各自的成本结构，找到交叉点行数。
3. 实现矩阵乘路径，核对读写的连续性确实达成、被重排维度整块驻留。
4. 以交叉点为界接入分流，小形状与不支持的类型/排布回退到原实现。
5. 固定其它条件做同口径 A/B，比较离散读写比例、有效带宽、向量单元占用与目标 kernel 时间，并单独列出交叉点两侧的表现。

## 6. LLM 前置问题

该变换与数据无关吗？置换矩阵怎么构造、取值是否为零与正负一？被重排的维度能整块驻留吗？交叉点行数是多少？不支持的类型与排布怎么回退？

## 7. 验收标准

核对恒等置换、带符号置换、重复坐标拒绝路径、小规模分流及特殊值。对照原置换的数值和端到端耗时。

这些验证须在目标设备和 SDK 上完成。证据缺失、正确性不通过或端到端无收益时，保留原路径。

## 检索卡（短卡）

动作：按输出坐标构造固定 0/±1 矩阵，在准入形状用 Cube 执行置换。
适用：目标 Mmad 允许的浮点格式和可构造的固定带符号置换。
限制：矩阵每行、每列恰好一个 ±1，保持 NaN、Inf 与符号零合同。
范围：固定符号置换。
检索词：discrete_permute_as_matmul、固定置换、符号矩阵、gather、Cube。
机会：实际离散事务和向量占用高，Cube 通路可能更快。
代价：矩阵系数、打包、额外乘加和启动会增加成本。
