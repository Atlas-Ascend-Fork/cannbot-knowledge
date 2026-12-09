---
type: Optimization
title: "对称结果仅算三角区域并转置回填"
description: "仅在证明最终结果对称且浮点契约允许镜像时，计算单侧三角并回填另一侧，消除重复矩阵计算；保留完整输出写入与对角尾块正确性。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.programming_model.execution_unit.vector, topic.tiling, topic.implementation.synchronization]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/symmetric_matmul_triangle_compute_mirror/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：对称结果仅算三角区域并转置回填

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/symmetric_matmul_triangle_compute_mirror.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

对称矩阵的两侧互为转置，可将输出任务限制为下三角，非对角 tile 计算一次后分别写入原位置和转置位置。对角 tile 仍需生成完整合法结果；可以完整计算该 tile，不能直接用非对角回填规则重复写它。计算节省受对角块、尾部和实现粒度影响，不能机械宣称精确减半。

与稀疏分块任务均衡类策略不同，本条利用结果对称性消除计算，再补齐完整输出；它没有使上三角成为可省略的输出。

## 2. 性能问题模式

通用 GEMM 对完整方阵执行重复的对称位置计算，Cube 计算位于关键路径。记录实际 MMAD 数、参与乘加的输出 tile 数、转置指令数及完整输出写入字节。完整矩阵 store 仍然必要，本策略不声称写入量减半。

## 3. 正确性红线

- 必须证明完整目标结果精确数学对称，而非仅证明输入对称。一般矩阵乘积 AB 不保证对称；两个对称输入的乘积也不能直接套用。
- 浮点独立计算的两侧可能有不同舍入，必须确认验证契约允许共享一侧结果的镜像；要求与原完整 GEMM 逐位一致时不能默认合法。
- 非对角 tile 对应两个互不重叠输出区域且只有一个生产者；对角 tile 只写一次，尾 tile 的有效范围和转置地址独立检查。
- Bias、量化参数、缩放、激活、mask、旧输出累加等 epilogue 均须保持对称；不对称后处理禁止在其后直接镜像。
- 转置暂存、输出布局与同步合法，不以读未完成输出再回填制造竞争；全矩阵的所有有效元素最终均被覆盖。

## 4. 泛化条件

适用范围限于目标重载支持的 Mmad 存储布局和向量转置分块。对同一输入的 Gram 型计算逐项证明真对称、类型与舍入合同，镜像块按独立输出归属写回。参见[Mmad 支持范围](../../../apis/simd_api/basic_api/cube_compute_isasi/mmad_compute/mmad.md)和[合法镜像转置](../../../apis/simd_api/basic_api/memory_vector_compute/data_layout_conversion/transpose.md)。

适用：结果与后处理对称性均可证明，数值契约允许镜像，计算节省大于三角调度和转置成本。拒绝：仅输入对称或近似对称；非方阵；非对称 epilogue；逐位契约不允许；搬出或转置已主导；小矩阵的对角与尾块开销过大。稀疏调度均衡可另行组合，但单独验证。

## 5. 实施步骤

1. 证明结果对称与数值契约，列出 epilogue 条件和反例拒绝路径。
2. 枚举下三角任务并建立镜像所有权，先完整计算对角 tile。
3. 非对角结果在合法暂存中转置，写回两个区域；保留完整输出容量与写入预算。
4. 验证对角、非整块方阵和数值边界，比较 MMAD 数、转置开销、存储字节及完整 kernel 时间。

## 6. LLM 前置问题

对称的是最终结果还是输入？为什么乘积对称？舍入契约允许镜像吗？后处理是否保持对称？对角与尾 tile 如何避免重复写？完整输出写入成本占多少？

## 7. 验收标准

全矩阵输出符合数学与数值契约，无写入竞争；MMAD 工作量确实减少，镜像转置与全矩阵写回成本计入后目标 kernel 改善。若计算未减少，则消冗余机制未实现；若计算减少却时间不降，说明当前目标受其他路径限制，应回退或拒绝适用。

## 检索卡（短卡）

动作：对称结果仅算三角区域并转置回填。
适用：目标重载支持的 Mmad 存储布局和向量转置分块。
限制：必须证明完整目标结果精确数学对称，而非仅证明输入对称。一般矩阵乘积 AB 不保证对称；两个对称输入的乘积也不能直接套用。
范围：对称 MatMul 的输出块覆盖、对角块及镜像写回。
检索词：symmetric_matmul_triangle_compute_mirror、equivalence_rewrite、wasted_work、cube_compute_bound、instruction_count、stage_time_share。
机会：采集定位到 wasted_work、cube_compute_bound 位于关键路径，且可通过 instruction_count、stage_time_share 直接验证改善。
代价：转置暂存、输出布局与同步合法，不以读未完成输出再回填制造竞争；全矩阵的所有有效元素最终均被覆盖。
