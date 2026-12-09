---
type: Optimization
title: "小规模/不规则段的标量与向量自适应路由"
description: "按输入规模与尾块特征在标量与向量路径间自适应分流，避免小规模走向量或大规模走标量。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.precision, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/hybrid_scalar_vector_adaptive_dispatch/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：小规模/不规则段的标量与向量自适应路由

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/hybrid_scalar_vector_adaptive_dispatch.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

向量路径的优势建立在足够多的元素与规则访问上：一次装载、满 lane 计算、一次写回。对于极短段、强不规则索引或需要逐元素分支的尾部处理，向量路径的 setup（mask 构造、地址计算、对齐/尾块处理）可能超过实际计算，甚至比标量逐元素更慢；反之，段稍大后标量的每元素成本又迅速落后。

改造是保留标量与向量两条等价路径，按可冻结的形状/段长/规则性路由：短且不规则的段走标量，长且规则的段走向量。路由只依赖 host 可确定的元数据，不依赖运行期数据值。

反事实：统一走向量时，短段被 setup 开销主导；统一走标量时，长段每元素成本高。自适应路由让每类段走各自更优的路径。

边界：两条路径必须数值等价（舍入、特殊值、顺序契约）；标量路径的逐元素顺序可能与向量不同，若精度合同要求固定顺序，必须验证或保持同序。阈值由目标设备实测标定，不能照搬源案例；路由分支本身有代码体积与 I-cache 成本，路径过多会抵消收益。

## 2. 性能问题模式

- 短段/不规则段的耗时与段长不成比例，固定 setup 占比高。
- 同一算子内既有很短的尾段，也有很长的规则段，统一路径总有一端受损。
- 向量路径在短段上指令数少但有效工作更少；标量路径在长段上每元素成本高。
- 时间线上短段处理段出现明显固定开销。

反向判据：所有段都足够长且规则，或所有段都极短，则单一最优路径即可，不需要路由。

## 3. 正确性红线

- 两条路径必须数值等价：舍入、特殊值、累加/归约顺序与输出布局一致；顺序敏感时不能只验证「差不多」。
- 路由判据只能依赖 host 可冻结的 shape/段长/规则性/dtype，不能依赖运行期数据值。
- 标量路径必须正确处理非对齐、tail、零长度与越界保护。
- 向量路径的 mask/对齐在短段上不能越界访问。
- 路由分支的代码体积与 I-cache 影响必须计入；不能为每个小变体都开一条路径。
- 阈值必须实测标定，两条路径在阈值两侧都要回归。

## 4. 泛化条件

适用：

- 同一算子内段长/规则性差异明显，单一向量或标量路径总有一端受损。
- 两条路径可实现数值等价。
- 路由判据可在 host 侧冻结。
- 短段固定开销或长段每元素成本之一可见。

不适用 / 需退回：

- 段长分布单一，单一最优路径足够。
- 两条路径无法保证数值等价。
- 路由判据依赖运行期数据。
- 路径数量导致代码体积/I-cache 恶化。

与 [degenerate_matmul_vector_route（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/degenerate_matmul_vector_route/strategy.md) 的分流：后者处理退化矩阵乘形态的向量等价；本条是更一般的段级标量/向量路由。与 [host_padding_elision_vector_small_matmul](../cv_950/host_padding_elision_vector_small_matmul.md) 的分流：后者按小形状在填充+Cube 与向量之间路由；本条在标量与向量之间路由。与 [vf_register_peak_path_split](vf_register_peak_path_split.md) 的分流：后者按 shape 拆 VF 路径以降峰值；本条按规模/规则性选执行单元。

## 5. 实施步骤

1. 统计段长/规则性分布与两路径的每段成本，找出交叉点。
2. 实现标量与向量两条数值等价路径，覆盖 tail/非对齐/零长度。
3. 定义 host 可冻结的路由判据，标定阈值。
4. 控制路径数量与代码体积，避免 I-cache 反向影响。
5. 在阈值两侧、短段、长段、不规则段上回归。
6. 比较总时间、固定开销占比与端到端。

## 6. LLM 前置问题

段长/规则性分布如何？两路径的成本交叉点在哪里？两条路径能否数值等价（含顺序契约）？路由判据是否只依赖 host 可冻结信息？路径数量对代码体积/I-cache 的影响多大？

## 7. 验收标准

短段与长段各自走更优路径，总时间改善；两条路径输出一致；阈值两侧、tail、非对齐、零长度全部覆盖；路径数量不导致代码体积/I-cache 恶化。若段分布单一，删除路由并保留单路径。

## 检索卡（短卡）

动作：小规模/不规则段的标量与向量自适应路由。
适用：同一算子内段长/规则性差异明显，单一向量或标量路径总有一端受损。
限制：两条路径必须数值等价：舍入、特殊值、累加/归约顺序与输出布局一致；顺序敏感时不能只验证「差不多」。
范围：设备小规模、不规则数据段的 Scalar/Vector 路由。
检索词：hybrid_scalar_vector_adaptive_dispatch、shape_specialized_routing、generic_path_penalty、scalar_overhead、vector_lane_underutilization、shape_sweep_variance、kernel_duration、vector_lane_utilization。
机会：短段/不规则段的耗时与段长不成比例，固定 setup 占比高。
代价：分派判断与两套路径有额外开销；小任务节省的计算时间可能被判断成本抵消。
