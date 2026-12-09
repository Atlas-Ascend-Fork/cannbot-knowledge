---
type: Optimization
title: "按目标写通路粒度评估部分写开销"
description: "当实测确认部分写的命令或事务开销时，按真实地址和有效写长度比较合并写、分核及端到端耗时。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.tiling, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/sub_native_write_fill_amplification/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：按目标写通路粒度评估部分写开销

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/sub_native_write_fill_amplification.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

短于目标写通路事务粒度的写出可能增加命令、事务或合并开销。是否触发补齐、是否放大应答时延以及放大发生在哪一层，取决于实际指令、地址、传输方向和硬件。来源中的慢路径和倍数是案例观测。

先按每核有效字节和物理地址统计写笔长，再对照合法合并写或减少分核的候选。用同口径计数与时间线区分命令构造和访存成本。尾段保留目标重载支持的精确写出。

## 2. 性能问题模式

- 写通路忙碌占比很低却能解释显著的整体或尾段劣化。
- 小规格用例耗时与数据量弱相关；数据量减半而耗时基本不动。
- 写命令长度分布中出现非对齐的短笔；为铺满核数而拆出的输出簇粒度极小。
- 对照信号：在有效地址相同的情况下，合法合并后写命令数、排队或应答时延下降。
- 读侧对偶：读长度在多层对齐约束下级联截断，出现低于读侧粒度上限的短笔（来源 §十六之二 T五）。

## 3. 正确性红线

- 补齐语义必须保证补齐出的字节不落盘、不覆盖相邻数据，填充值与填充方式正确。
- 输出含多类数据（数值与索引等）时不可跨类合并写。
- 合并相邻输出簇时必须保持写出顺序与覆盖关系；多核分区的写出范围不得重叠。

## 4. 泛化条件

适用：分核粒度与写出长度可由算法侧调整、且单核写出可能低于原生粒度的场景。

不适用：计算受限；或每核写出天然远大于原生粒度。

边界：与 [scattered_small_write_aggregation（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/scattered_small_write_aggregation/strategy.md) 的分流——那条是同一核内多笔碎写的归并（写侧聚合），本条对照分核粒度对部分写开销的影响，同核聚合不可行时仍可扫描分核。与 [transaction_granularity_effective_bandwidth（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/transaction_granularity_effective_bandwidth/strategy.md) 的分流——那条核算包粒度整数倍带来的带宽兑现率，本条核算部分写补齐带来的时延放大。与 [datablock_aligned_vector_store](datablock_aligned_vector_store.md)、[aligned_transfer_granularity（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/aligned_transfer_granularity/strategy.md) 的分流——那两条分别处理整块对齐写与跨核搬运长度取整，本条处理低于粒度时通路退化到补齐慢路径的因果。与 [core_count_realization_divisibility](../vec_950/core_count_realization_divisibility.md) 的分流——那条管分核的整除性对齐，本条在实测存在部分写开销时补充写侧分核约束。

## 5. 实施步骤

1. 统计每核写出长度分布与笔数，标出低于原生粒度的笔。
2. 优先合并相邻输出簇：同一核可连续写出的部分不要拆给不同核。
3. 合并不可行时评估缩减参与核的方案，尾核可以走安全的独立短写路径。
4. 对比小规格的分核收益、负载差异和实际写事务。
5. 复测写笔数、笔长分布与写应答时延，确认放大环节消失。
6. 若读侧也有短事务，按其独立方向、字段和粒度检查。

## 6. LLM 前置问题

写通路的原生粒度与线粒度是多少？当前每核写出长度与笔数分布如何，是否低于原生粒度？整体劣化是否伴随写通路忙碌占比很低？访存接口时延与写指令占用时长哪个放大了？

## 7. 验收标准

先验地址覆盖、尾写和输出逐元素一致。再在同有效输出规模下比较写笔数、笔长分布、应答时延和端到端耗时。

## 检索卡（短卡）

动作：按目标写通路粒度评估部分写开销。
适用：分核粒度与写出长度可由算法侧调整、且单核写出可能低于原生粒度的场景。
限制：补齐语义必须保证补齐出的字节不落盘、不覆盖相邻数据，填充值与填充方式正确。
范围：多核结果写回的块粒度与底层写事务填充。
检索词：sub_native_write_fill_amplification、writeout_optimization、task_granularity_mismatch、latency_exposure、latency_distribution、write_traffic_bytes。
机会：写通路忙碌占比很低却能解释显著的整体或尾段劣化。
代价：扩大写块可能减少铺核并增加尾部空工作；需用实测事务和完成时间比较。
