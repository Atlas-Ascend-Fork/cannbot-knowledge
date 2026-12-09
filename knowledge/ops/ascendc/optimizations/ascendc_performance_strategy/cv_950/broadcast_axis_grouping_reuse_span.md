---
type: Optimization
title: "把广播轴在遍历序上聚拢以扩大小操作数的复用跨度，并按副作用与循环数准入"
description: "重排外层遍历让小操作数在连续块中保持同一地址映射，同时核对输出归属和写流量。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.tiling, topic.precision, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/broadcast_axis_grouping_reuse_span/strategy.md
  role: supporting
created_at: "2026-12-02T06:22:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：把广播轴在遍历序上聚拢以扩大小操作数的复用跨度，并按副作用与循环数准入

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/broadcast_axis_grouping_reuse_span.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

多轴广播的张量按默认轴序切分时，广播轴被打散在不同层级，而缓存复用要求"当前更新的最高位轴及其之前的轴都是广播轴"才成立，默认轴序下该条件时断时续，小操作数反复重搬。改造是重排外层轴的更新顺序，把广播轴提前聚拢，使缓存条件连续成立；优先保持现有块归属；若重排影响分核，重算边界并验证独占写回。

收益来自复用跨度：小操作数跨多轮复用，搬运次数显著下降。

若原顺序已能复用，收益可能很小。重排可能打散连续输出写，增加缓存写流量；短循环也可能无法摊薄索引开销。

边界：块内无广播行为时读基本命中共享缓存，缓存收益甚微；块外无广播轴时不会发生缓存；主路径缓存命中率已很高时收益被掩盖；循环轮次少的小形状有头开销风险，须按轮次下限在调参侧规避。

## 2. 性能问题模式

- 同一小操作数被反复搬入，且搬运集中在少数几根轴的内层循环。
- 开启缓存后部分核明显变慢，整体耗时分布出现双峰。
- 小形状开启优化分支后略慢于关闭时（固定头开销摊不开）。
- 共享缓存写相关计数（冲突、写回）在开启缓存后上升。
- 互为广播的形态（弱）：两输入互为广播时搬入无需做真广播，可增大每次处理量以减少循环次数——把广播展开放进块内计算，而不是展开在搬入路径上（与 [short_tail_axis_onchip_layout_adaptation](../vec_950/short_tail_axis_onchip_layout_adaptation.md) 对照）。

## 3. 正确性红线

- 重排后各作用的索引与偏移必须与重排前语义一致（元素级等价），广播轴聚拢不得改变输出布局。
- 缓存对象的地址、有效区域与内容在复用跨度内必须不变；同一槽位在最后读者完成前不得覆盖。
- 均匀切分后每个核的边界与尾块处理要重算，避免越界或漏算。
- 准入门槛必须按形状生效，不得把循环轮次少的形状硬拉进优化分支。

## 4. 泛化条件

适用：多轴广播（含分组形态）的逐元素计算。

matmul 家族的迁移路径：量化矩阵乘沿输出维切块时把逐通道参数块与遍历序对齐（同一量化组的输出块连续遍历，使参数块跨块复用）、分组矩阵乘按组聚拢参数读取。

不适用：缓存对象随遍历变化；共享缓存命中率已很高；循环轮次太少（准入不过）。

分流：缓存动作本身归 [row_invariant_small_data_broadcast（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/row_invariant_small_data_broadcast/strategy.md)；本条的独立因果是"遍历序重排决定复用跨度能否连续成立，加重排的写副作用与轮次下限准入"，与 [l2_serpentine_macro_tile_traversal（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/l2_serpentine_macro_tile_traversal/strategy.md)、[l2_hit_rate_split_direction（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/l2_hit_rate_split_direction/strategy.md) 互指但不重合；多核负载均衡部分与 [weighted_varlen_block_partition（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/weighted_varlen_block_partition/strategy.md)、[core_count_realization_divisibility](../vec_950/core_count_realization_divisibility.md) 相邻。

## 5. 实施步骤

1. 标出各输入在当前遍历序下的广播轴集合与复用跨度（缓存条件连续成立的轮数）。
2. 选择"块内与块外都有广播轴、且广播轴规模最大"的输入作为重排依据。
3. 只重排外层遍历，将小操作数映射相同的块连续访问。保持原广播物化位置和每块处理量；确认地址、量化参数与当前块匹配。
4. 同步修改索引更新逻辑与缓存条件。
5. 设准入门槛：循环轮次下限（低于则不走缓存分支）、块内与块外均须有广播轴。
6. 对照打点核算共享缓存写冲突与地址交织，出现劣化则对该形状关闭缓存分支。

## 6. LLM 前置问题

各输入的广播轴有哪些？默认遍历序下缓存条件能连续成立几轮？块内、块外是否都有广播轴、块外广播轴规模是否足够大？主路径共享缓存命中率多少？循环轮次多少（是否够摊薄多出的调参数据与标量开销）？重排后多核负载是否仍均匀、写访问模式是否恶化？

## 7. 验收标准

小操作数搬运次数随复用跨度下降；平均收益为正且无劣化超过阈值的形状；多核耗时分布收敛；共享缓存写冲突计数不上升；小形状与轮次不足的用例不进优化分支且不回归。

## 检索卡（短卡）

动作：将小操作数映射相同的块排到连续的外层迭代。
适用：多轴广播中逻辑相同的小操作数因遍历顺序被重复加载。
限制：保持索引、输出布局、独占写回和缓存槽生命周期。
范围：外层遍历次序与复用跨度。
检索词：broadcast_axis_grouping_reuse_span、广播轴、遍历重排、重复加载、写缓存冲突。
机会：多个连续处理的块可用同一份小操作数，并降低搬运次数。
代价：索引更新和重排可能增加头开销、写流量或核间长尾。
