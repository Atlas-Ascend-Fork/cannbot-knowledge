---
type: Optimization
title: "按负载均衡单位与搬运粒度在批处理模板与逐块模板之间路由"
description: "固定输入合同，按最忙核、有效搬运粒度与实测耗时选择按批或按块分核的合法模板。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.programming_model.execution_unit.vector, topic.tiling, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/batch_load_unit_template_routing/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：按负载均衡单位与搬运粒度在批处理模板与逐块模板之间路由

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/batch_load_unit_template_routing.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

批处理模板按整批分核，逐块模板按单批内基本块分核。批数少时，整批分配可能留下空核或重尾；每批很小时，逐块方案也可能产生碎片搬运。用每核实际工作量和单次有效载荷解释差别。保持批次边界、实际 stride、尾块和广播规则。

## 2. 性能问题模式

- 按批分配后有空核或重尾，或逐块拆分后小事务与发射成本升高。
- 切换候选时同时记录活跃核、最忙核、单次有效载荷、MTE 等待及整体耗时；命中率变化需要采集支持。

## 3. 正确性红线

- 模板切换后输出布局与语义必须一致，含批维与尾块。
- 检查批或组 stride、广播来源、量化参数映射、输出归属及非整除尾块。
- 只切换已支持相同输入合同的模板。改写批维、放宽模板支持范围或修改尾段合成规则均须独立验证。

## 4. 泛化条件

适用：多批、多组形态且存在负载单位不同的两种以上模板。

matmul 家族的迁移路径：批矩阵乘的批模板与逐块模板路由；分组矩阵乘的分组分核单位选择，组内块粒度对组粒度；量化矩阵乘多批场景下量化参数广播与负载单位的匹配。

不适用：单批或负载天然均匀的场景。

分流：[mn_multicore_partition（A3）](../cv_a3/mn_multicore_partition.md) / [mn_multicore_partition（950）](mn_multicore_partition.md) 讲宏块粒度的任务分区，本条讲以哪一级为负载单位选模板，两条互指；变长与加权分核归 [weighted_varlen_block_partition（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/weighted_varlen_block_partition/strategy.md)；核数与块数整除性归 [core_count_realization_divisibility](../vec_950/core_count_realization_divisibility.md)；搬运体量的双向窗口归 [transfer_burst_volume_double_sided_window](../vec_950/transfer_burst_volume_double_sided_window.md)；把批维折进输出维走非批实现见 [broadcast_batch_fold_into_m（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/broadcast_batch_fold_into_m/strategy.md)，本条是其矩阵乘侧的对偶。

## 5. 实施步骤

1. 固定 dtype、形状、批维和输出合同，确认两个模板的准入条件和容量。
2. 对照测活跃核、最忙核、搬运粒度与总耗时；在少批和多批、短尾和长尾的分界附近加样。
3. 按通过精度的目标设备曲线设派发范围，保存边界慢例和失败用例。

## 6. LLM 前置问题

核间负载按哪一级分配、分布如何？单次搬运量多少、核数用满了吗？批数能否取到可合成尾段的值、限制来自哪里？改批数后命中率会不会变差？

## 7. 验收标准

输出覆盖和数值合同一致，候选需在目标形状区间稳定优于原派发。精度失败、无稳定净收益或目标不满足模板准入时恢复原派发。

## 检索卡（短卡）

动作：对照按批和按块分核的已有模板，按最忙核与有效搬运粒度选派发。
适用：多批或多组输入存在两种合法模板，且负载尾部或碎片请求影响耗时。
限制：保持真实批维、广播、尾块、参数映射和数值合同。
范围：相同输入合同内的已有模板派发。
检索词：batch_load_unit_template_routing、批处理模板、逐块模板、活跃核、搬运粒度。
机会：整批分配出现空核或重尾，或逐块路径产生大量短请求。
代价：需要维护两种模板的准入区间及反例，派发收益须覆盖额外开销。
