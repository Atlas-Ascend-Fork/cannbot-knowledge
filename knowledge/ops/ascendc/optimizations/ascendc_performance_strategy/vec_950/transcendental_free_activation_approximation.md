---
type: Optimization
title: "用不含超越函数的近似公式替换级数实现"
description: "当激活或归一化的超越函数位于向量关键路径时，评估在受控输入区间使用多项式等近似，并验证误差、特殊值与端到端收益。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/transcendental_free_activation_approximation/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：用不含超越函数的近似公式替换级数实现

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/transcendental_free_activation_approximation.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

目标平台常常缺少部分超越指令：没有开方指令时开方用"指数乘对数"实现，双曲正切用指数分式实现，幂函数也用指数。这些替代写法由多条低并行度指令串成，每个元素都要走一遍，向量单元被占满——激活与归一化类的大算子与对照实现的差距主要来自这里。

改造是换公式：先减少超越函数的调用次数（近似迭代），再用完全不含超越函数的方案（截断激活、符号函数近似），系数按输入值域拟合。收益是逐元素段的向量周期直接下降。

反事实：不换公式则每个元素都走超越指令，向量周期无法下降。

边界：必须过整网精度门限，不能只看单算子；近似区间要覆盖输入值域；需防溢出与非有限值；精度余量小的路径不得默认启用，必须留配置开关可回退。

## 2. 性能问题模式

- 向量类算子剖面中超越函数指令占比高。
- 激活与归一化类算子整网耗时占比大，且落后对照实现。
- 单算子耗时与元素数之比明显高于同类算子。
- 同一算子换一种等价近似后耗时跳变。

## 3. 正确性红线

- 近似须过整网精度门限。
- 输入值域覆盖与分段边界必须正确。
- 对有限输入，不得超出原算子合同允许的溢出范围。NaN、无穷与定义域外输入按参考语义检验，不能因近似而改写。
- 不因省指令破坏单调性等被下游依赖的语义约定。

## 4. 泛化条件

适用：matmul 家族的迁移路径——量化矩阵乘的反量化加激活尾段、混合专家门控的归一化与激活、矩阵乘融合尾段中的归一化与激活。

不适用：精度余量极小，或验收要求逐位对齐的路径。

分流：与 [precision_tier_path_gating（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/precision_tier_path_gating/strategy.md) 互补——那条按瓶颈与精度档位切换快慢路，本条直接换公式；两者可叠加但要分别记账。

## 5. 实施步骤

1. 定位超越函数指令占比与目标算子的耗时构成。
2. 选近似方案（多项式、符号函数、截断激活），对输入值域扫描求最大误差。
3. 单算子耗时与整网精度双验证。
4. 按精度余量决定是否默认启用，并保留配置开关。

## 6. LLM 前置问题

目标平台是否支持开方、符号函数等指令？允许的整网精度余量是多少？输入值域与离群值范围？是否有可复用的现成近似实现？

## 7. 验收标准

单算子耗时较原级数实现下降；整网精度不低于基线；极端与特殊输入满足参考语义；开关可回退。

## 检索卡（短卡）

动作：在已验证的输入区间用多项式或分段近似替换昂贵的超越函数实现，保留参考路径。
适用：matmul 家族的迁移路径——量化矩阵乘的反量化加激活尾段、混合专家门控的归一化与激活、矩阵乘融合尾段中的归一化与激活。
限制：核对值域、单调性、误差合同和非有限值行为；要求逐位对齐时保留原实现。
范围：向量激活与归一化的逐元素数学函数。
检索词：transcendental_free_activation_approximation、algorithm_restructuring、slow_instruction_throughput、vector_bound、op_class_cost_share、throughput_ratio_vs_ceiling、stage_time_share、performance_step_change。
机会：向量类算子剖面中超越函数指令占比高。
代价：近似引入数值误差，附加分段与回退可能抵消省掉的指令开销。
