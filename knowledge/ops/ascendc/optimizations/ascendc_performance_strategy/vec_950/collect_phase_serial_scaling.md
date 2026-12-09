---
type: Optimization
title: "归集段随核数增长的串行化与树形化修复"
description: "归集段随核数增长的串行化与树形化修复（机制先验草案，采用前须在目标硬件对照验证）。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.tiling, topic.implementation.synchronization, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/collect_phase_serial_scaling/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：归集段随核数增长的串行化与树形化修复

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/collect_phase_serial_scaling.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

两阶段归约由"全核计算部分和"与"跨核归集"两段构成。归集段的工作量随参与核数增长：部分和的份数等于核数，归集前要为每份计算汇聚地址、逐份加载再合并；而这段常常落在单核上串行执行——因为归集并行度取决于归约输出长度：输出长度不足一个向量处理宽度时无法再分，归集核数退化为一（只有一个核执行）。

于是出现核数越多、串行段越重的反噬：并行段因核数增加而变快，归集段却随核数线性变重（地址计算与加载笔数正比于份数），串行占比上升，最终吞噬并行收益，端到端比反而低于单核基准的相应倍率。量化口径是串行段占比所对应的多核加速上限：串行占比越高，上限越低。

修法有三档：输出长度达到一个向量处理宽度以上时，按归约轴把归集切到多核并做两级归约；输出短于此宽度时，把单级归集改为树形归约，让每层参与核数减半，把"一个核归集全部份数"改为对数的层级；同时给每核数据量设下限，避免为增加并行度而把归集段本身放大。

## 2. 性能问题模式

- 同步点之后只有一个核有工作，其余核空闲等待。
- 归集段耗时随核数近似线性上升；地址计算与加载笔数正比于部分和份数。
- 三阶段中尾段（排空）占比很高，串行占比直接压低多核加速上限。
- 核数扫描中归集段收益为负。

## 3. 正确性红线

- 树形或多级归约须满足结合律；带索引的极值类归约必须带索引比较，不能只比数值。
- 层级与同步点变化后须重算依赖关系，不得出现读到未完成部分和的情况。
- 归集分核的每核覆盖区间必须不重叠且合计为全集。

## 4. 泛化条件

适用范围限于已知序列合并可按独立输出块平行收口的场景。局部状态全写完并同步可见后再分块合并。参见[串行和分核收口实现](../../../operators/aclnn/math/math/max_dim_950.md)和[按独立输出分块收口](../../../operators/direct/math/math/arg_max_950.md)。

适用：两阶段归约结构；归集段成本随核数增长且并行度受输出长度限制。

不适用：单核计算；或归约输出长度天然足够铺满归集并行度。

边界：与 [multicore_split_k_with_final_reduction（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/multicore_split_k_with_final_reduction/strategy.md) 的分流——那条规定多核切归约维加完整部分和归约的正确性结构；本条给出归集段成本随核数增长的量化、串行占比约束、小输出的单核归集判据与树形化修复路径，二者互为引用。与 [carry_layer_online_partial_merge](../cv_950/carry_layer_online_partial_merge.md) 的分流——那条用在线归并消掉显式归集段（结构性替代），本条在保留两阶段结构的前提下优化归集段本身。与 [reduction_tree_fixedpoint（A3）](../cv_a3/reduction_tree_fixedpoint.md) / [reduction_tree_fixedpoint（950）](../cv_950/reduction_tree_fixedpoint.md) 的分流——那条是核内归约的树形结构与定点事件同步，本条是核间归集段的层级重构。与 [status_poll_partition_vector_digest](../cv_950/status_poll_partition_vector_digest.md) 的分流——那条按核分摊状态等待，本条分摊的是归集工作本身。与 [crosscore_sync_loop_depth_placement（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/crosscore_sync_loop_depth_placement/strategy.md) 的分流——那条管跨核同步插入位置，本条管归集阶段的工作划分。

## 5. 实施步骤

1. 量化归集段：份数、地址计算量、加载笔数、终归约耗时，算串行占比。
2. 用输出长度与向量处理宽度之比判归集并行度上限。
3. 输出足够长时按归约轴把归集切到多核，并做两级归约。
4. 输出较短时改为树形归约，逐层减半参与核数。
5. 给每核数据量设下限，抑制归集段因份数增加而放大。
6. 回归归集段耗时、空闲核占比与精度。

## 6. LLM 前置问题

归集段耗时与串行占比是多少？部分和份数等于参与核数吗？归约输出长度与向量处理宽度之比是多少、归集能开几个核？是否有结合律约束或索引需要参与比较？

## 7. 验收标准

归集段耗时下降、空闲核占比下降、串行占比对应上限提升；端到端比提升；数值与基线一致（含索引类归约的边界值）；树形层级与同步正确。

## 检索卡（短卡）

动作：归集段随核数增长的串行化与树形化修复。
适用：已知序列合并可按独立输出块平行收口的场景。
限制：树形或多级归约须满足结合律；带索引的极值类归约必须带索引比较，不能只比数值。
范围：多核局部结果完成后的全局归集与合并。
检索词：collect_phase_serial_scaling、admission_gating、parallelism_ceiling、core_underutilization、effective_core_count、stage_time_share、dram_traffic。
机会：同步点之后只有一个核有工作，其余核空闲等待。
代价：层级与同步点变化后须重算依赖关系，不得出现读到未完成部分和的情况。
