---
type: Optimization
title: "多个逐元素缩放因子先在标量域合并成一个再乘"
description: "按实际广播组在标量域预合并多个缩放因子，再对张量做一次乘法。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/scale_chain_precombination/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：多个逐元素缩放因子先在标量域合并成一个再乘

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/scale_chain_precombination.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

缩放链常按原始表达式逐级施加：先乘反量化系数甲、再乘反量化系数乙、再叠一个缩放常量。每级都要完整遍历一次张量，中间结果落回片上缓冲再读出来，逐元素乘法次数与表达式层级一致、与张量规模成正比——而这些乘法在数学上可以合并成一次。

改造是利用乘法结合律，把作用在同一张量上的标量系数，或按行、按块、按组变化的一组系数，先在标量域相乘合并成一个系数，再对张量做一次乘法；缩放常量与系数同源时一并并入。省掉的是中间级遍历与中间缓冲往返。

反事实：不合并则每级缩放各遍历一次张量，多出与规模成正比的乘法条数与中间缓冲往返，链越长浪费越大。

边界：只对满足结合律的纯乘法链成立，混入加、减、比较、类型转换的链不得合并；合并会放大量级或缩小量级，合并后系数必须在目标精度动态范围内；系数形状与广播维度所表达的语义不得改变；存在顺序敏感的成对操作（先量化后反量化）时不得重排。

## 2. 性能问题模式

- 同一张量上串了多级缩放或反量化乘法，逐元素乘法条数与表达式层级一致。
- 该段耗时随张量规模线性增长，且中间结果反复落回片上缓冲再读出。
- 合并后同形状耗时下降而逐元素输出不变，证明原耗时来自链式重复遍历。

## 3. 正确性红线

- 只允许重排纯乘法链；含加法、减法、比较、类型转换的链一律不得合并。
- 系数预合并改变数值量级，必须校核「合并系数乘张量」的动态范围；上溢与下溢都是静默精度错。
- 合并改变浮点舍入路径，必须按该算子精度口径逐元素验收，并对极大、极小系数专门造例。
- 系数按行、按块或按组不同时，合并必须保持逐元素对应关系，不得跨组混并。

## 4. 泛化条件

适用范围以 FP8 Q/K 的两个标量 dequant scale 预合并后供 QK Fixpipe 消费为例。逐组验证广播坐标、目标舍入与特殊值合同，PV 的独立系数沿用原实现。参见[QK 标量系数预合并](../../../operators/aclnn/transformer/attention/block_sparse_attention_950.md)。

适用：量化路径上的逐元素缩放与反量化链、多因子加权（如缩放常量与反量化系数叠加）等乘法聚集处。

matmul 家族的迁移路径：量化矩阵乘把逐令牌、逐通道或逐组的量化因子先合并成每行或每列一个系数，再与结果相乘；分组矩阵乘按组在标量域预合并组内系数；矩阵乘结果与缩放常量在同一步相乘时一并并入。

不适用：链中含非乘法；算子顺序不可交换；合并后系数超出精度可表示范围。

分流：[single_pass_statistics_equivalence（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/single_pass_statistics_equivalence/strategy.md) 也是代数等价改写，但对象是把统计两遍压成一遍；[intermediate_dtype_cast_elision（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/intermediate_dtype_cast_elision/strategy.md) 消除的是冗余类型转换链；本条对象是逐元素乘法链的系数预合并。系数粒度与基本块的匹配见 [quant_param_granularity_block_matching（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/quant_param_granularity_block_matching/strategy.md)；用指数域位运算构造二的幂系数见 [power_of_two_scale_bitfield_derivation](power_of_two_scale_bitfield_derivation.md)。

## 5. 实施步骤

1. 列出作用在同一张量上的全部缩放因子及其施加次序。
2. 判定链是否为纯乘法、是否存在顺序敏感的成对操作。
3. 在标量域预合并系数，必要时按行、按块或按组分组，并校核合并后的动态范围。
4. 只保留一次与张量的乘法，删除中间缓冲与多余遍历。
5. 逐元素对照并按精度口径验收，含极值系数用例。
6. 复测该段耗时与端到端，确认收益不被系数计算本身抵消。

## 6. LLM 前置问题

链上有几个缩放因子、是否纯乘法且顺序可交换？合并后的系数动态范围是否安全？系数是按张量统一还是按行、按块、按组不同？合并改变的舍入结果按什么精度口径验收？

## 7. 验收标准

逐元素乘法次数下降，对应段耗时下降；精度口径达标；极值系数用例不溢出不下溢；中间缓冲往返消失；端到端不劣化。

## 检索卡（短卡）

动作：对同一张量连续应用多个纯乘法缩放时，按每个实际广播组在目标精度允许的标量域内计算乘积，再对张量做一次乘法。先核对系数的广播维度和数值范围；顺序敏感或存在中间量化、转换或裁剪时保留原路径。
适用：量化路径上的逐元素缩放与反量化链、多因子加权（如缩放常量与反量化系数叠加）等乘法聚集处。
限制：只允许重排纯乘法链；含加法、减法、比较、类型转换的链一律不得合并。
范围：逐元素缩放链的系数准备及向量乘法。
检索词：scale_chain_precombination、scale_chain_precombination、wasted_work、intermediate_traffic、instruction_count、stage_time_share、numerical_equivalence。
机会：同一张量上串了多级缩放或反量化乘法，逐元素乘法条数与表达式层级一致。
代价：系数相乘可能改变浮点舍入并放大上溢或下溢风险；精度不等价时保留原缩放顺序。
