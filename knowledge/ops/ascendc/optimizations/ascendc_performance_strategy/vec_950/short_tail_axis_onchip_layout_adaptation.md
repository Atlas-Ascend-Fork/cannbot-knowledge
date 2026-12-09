---
type: Optimization
title: "短归约尾轴的片上布局适配，让向量 lane 沿长轴展开"
description: "短轴搬运或向量利用率受限时，使用合法的连续搬入和片上重排，并保留尾块与归约语义。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.tiling, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/short_tail_axis_onchip_layout_adaptation/strategy.md
  role: supporting
created_at: "2026-12-02T06:22:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：短归约尾轴的片上布局适配，让向量 lane 沿长轴展开

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/short_tail_axis_onchip_layout_adaptation.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

需要转置或重排才能把向量并行度用满时，若被处置的尾轴连续段短于对齐粒度，搬运引擎的随路转置每条事务只搬运极少有效字节，实测带宽远低于规格，该段成为主耗时。另一条路——沿短轴直接发向量指令——同样不可用：单条指令的有效 lane 数由短轴长度决定，尾轴为一或个位数时绝大多数 lane 空转，且另一维增大只增加指令条数、不改变空 lane 占比。

处置分三层，按改动成本从低到高：

1. **从源头不生成短尾轴**：在 tiling 侧把并行维的切分下限钉在对齐粒度上，使每块搬入的连续段不低于一个对齐单元；
2. **对齐搬运 + 片上置换**：搬入按对齐粒度做连续或多重复搬运，布局适配在片上完成——寄存器级跨步取数（聚集），或二维跨步搬入直接完成物理转置，使 lane 沿长轴展开、每 lane 固定一行；搬出恢复布局后只写真实列；
3. **保持原布局做分组归约**：不便置换时在片上按原形态直接归约，避免任何转置。

需要注意：转置是手段不是目的。若无需搬动布局、仅靠聚集或分组归约就能让 lane 用满，就不做转置——置换自身的固定开销与重复次数上限会在中等规模区间形成性能空洞，收益随另一维长度**非单调**（见第四节两端准入）。

一种特殊形态（弱证据）：短轴方向上的数据本身是重复的（广播语义）时，连转置与聚集都不必做——用对齐搬移接口按对齐粒度搬入一份，再在片上缓冲内做广播展开，lane 同样沿长轴铺满。它省下的是「沿短轴逐行小事务」的无效搬运字节，接口的对齐搬移形态在同样数据量下单条耗时明显低于沿短轴的窄事务搬入，适合「短轴小且非数据块对齐、数据沿短轴重复」的场景（来源 noncaseA 其余机制）。

## 2. 性能问题模式

- 搬运段：单笔搬运的有效字节远小于对齐粒度；随路转置指令的单条耗时明显高于同字节量的连续搬运，关掉转置后单条耗时立刻下降；该段实测带宽远低于规格。
- 向量段：lane 有效比例可按「尾轴长度 ÷ 向量指令宽度」估算；同规模下向量指令条数与有效元素数之比远大于一，而搬运尚有余量。
- 两类现象都随尾轴变短而恶化；尾轴一旦对齐，性能立刻恢复——同一形状走两个分支做对比最能定位。
- 广播形态：数据沿短轴重复时现象不是 lane 空转，而是「每行一小笔」的搬运条数随另一维线性增长、单笔事务有效字节远低于对齐粒度（弱证据）。
- 反向观测：若置换的固定开销未随规模摊薄（打点显示转置搬入与恢复转置的耗时占比不下降），说明规模落在收益空洞里，应回退基线路径。

## 3. 正确性红线

- 填充值必须是该归约运算的单位元（求和取 0，连乘取 1，Max 取可表示下界，Min 取可表示上界；浮点合同允许无穷时分别用 −∞ 与 +∞），且仍须被掩码显式排除；填充区不得进入归约结果，也不得落入输出。
- 索引类归约的相等时语义：取靠前的索引；NaN 优先且传播，不能用比较结果直接做选择（NaN 与任何数比较均为假），须显式修正掩码。尾块路径的修正与主块一致。
- 置换改变归约合并顺序：分层或分段归约时每层都要带上本层起始偏移，跨段合并不得丢偏移；要求数值可复现的用例须固定合并顺序或回退基线路径。
- 掩码计数常为原地扣减语义：归约与输出两个阶段各自从本阶段长度初始化计数，输出阶段不得复用已归零的计数。
- 搬出按真实字节长度并跳过每行的对齐尾；对齐填充区不得被写出。
- 片上缓冲预算（含置换中转、索引与中间量）须在主机侧与核内使用同一份清单逐项对账，避免核内按过大的分块参数分配越界。

## 4. 泛化条件

适用范围以 A3 的池化窗口和 950 的小归约轴实现为例。只在目标重载支持的片上转置路径评估，核对逻辑坐标、尾段和布局恢复。参见[A3 片上布局变换](../../../operators/aclnn/nn/pooling/adaptive_max_pool3d.md)和[950 短轴布局变换](../../../operators/aclnn/nn/activation/softmax_backward_950.md)。

适用：需要转置或重排的尾轴连续长度小于一个对齐单元（约等于一个数据块或一个向量指令宽度）；另一维可并行且落在收益区间的两端；片上余量足够放置置换缓冲与展开后的数据；置换索引能由常量或模式生成。

不适用：尾轴本身足够宽（随路转置本就高效，改了纯亏）；规模小到搬运不是瓶颈；置换索引无法由常量或模式生成。

准入必须**两端叠加**：收益随另一维长度非单调——置换固定开销在中等规模区间无法摊薄，且分核数跳变带来锯齿，中间区间应回退基线。两端边界用平台量表达（如「每核行数不超过个位数」或「最短核行数不少于若干个向量宽度」），换核数或向量宽度后自动重算，不写死实例值。要求数值可复现的模式下不适用。

边界：与 [reduce_direction_dn_for_rowwise（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/reduce_direction_dn_for_rowwise/strategy.md) 的分流——那条靠改归约组织方向摊平开销，前提是行内元素足够多；本条正对短轴，手段是片上置换或聚集。与 [small_shape_fully_resident_template（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/small_shape_fully_resident_template/strategy.md) 的分流——尾轴可全载且另一维也小时优先全驻留模板，本条是尾轴短而另一维落在极端区间的补位。与 [index_staging_and_gather_direction](index_staging_and_gather_direction.md) 的分流——那条管索引数据的落片与聚集方向选择，本条管布局适配发生在搬运引擎还是片上，其聚集方向判据可在本条的片上环节引用。与 [aligned_transfer_granularity（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/aligned_transfer_granularity/strategy.md)、[datablock_aligned_vector_store](../cv_950/datablock_aligned_vector_store.md)、[vector_instruction_fill_and_fold（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/vector_instruction_fill_and_fold/strategy.md) 互不替代：本条治的是布局与 lane 占用，不是传输口径、写事务粒度或掩码满载。

## 5. 实施步骤

1. 判定两个前提：需要处置的尾轴连续字节数是否小于一个对齐单元；该段实测搬运带宽是否远低于规格。
2. 优先在 tiling 侧把切分下限钉在对齐粒度，从源头不生成短尾轴。
3. 否则改为对齐粒度的连续搬运（必要时用重复次数展开代替「转置成二维视图」），并在片上完成置换或聚集；lane 沿长轴展开、每条指令承载多行；若数据沿短轴重复（广播形态），改为搬入一份再片上广播展开（弱证据）。
4. 搬出时恢复布局，按真实长度写回并跳过每行的对齐尾；尾块走独立掩码分支。
5. 推导两端准入区间，在中间区间保留回退路径；核对主机与核内的片上预算清单。
6. 与基线模板做交错对比：准入区间内逐点验证无退化，中间区间抽样确认回退不劣化。

## 6. LLM 前置问题

需要处置的是哪条轴、其连续长度与对齐粒度的关系？该段实测带宽与规格的差距？另一维落在收益区间的哪一端？置换的固定开销与重复次数上限？片上余量是否放得下置换与索引缓冲？是否要求数值可复现？填充值取什么单位元、掩码由搬运侧还是计算侧负责？

## 7. 验收标准

精度：单位元填充、相等时取靠前索引、NaN 路径、尾块掩蔽四处逐用例通过；填充区不出现在输出中；置换前后与单核基线数值一致。

性能：目标段带宽或 lane 有效率提升；置换后向量段不劣化（代价不得转移到计算侧）；准入区间内无退化点、几何平均收益为正；中间区间回退路径与基线一致。广播形态（弱证据）须与逐行搬入的基线做数值一致性对照。若收益非正，不保留。

## 检索卡（短卡）

动作：先检查能否通过分块避免短的连续段。仍有短轴且搬运或向量利用率受限时，在 GM 合法区间内连续搬入，再通过片上置换、聚集或分组归约让 lane 沿长轴展开。结果按原布局和真实长度写出。
适用：需要转置或重排的尾轴连续长度小于一个对齐单元（约等于一个数据块或一个向量指令宽度）；另一维可并行且落在收益区间的两端；片上余量足够放置置换缓冲与展开后的数据；置换索引能由常量或模式生成。
限制：填充值必须是该归约运算的单位元（求和取 0，连乘取 1，Max 取可表示下界，Min 取可表示上界；浮点合同允许无穷时分别用 −∞ 与 +∞），且仍须被掩码显式排除；填充区不得进入归约结果，也不得落入输出。
范围：短尾轴归约的片上重排和向量 lane 分配。
检索词：short_tail_axis_onchip_layout_adaptation、onchip_layout_transform、layout_transform_overhead、vector_lane_underutilization、small_transfer_overhead、vector_lane_utilization、burst_length、transaction_fill_ratio、latency_distribution。
机会：搬运段：单笔搬运的有效字节远小于对齐粒度；随路转置指令的单条耗时明显高于同字节量的连续搬运，关掉转置后单条耗时立刻下降；该段实测带宽远低于规格。
代价：置换改变归约合并顺序：分层或分段归约时每层都要带上本层起始偏移，跨段合并不得丢偏移；要求数值可复现的用例须固定合并顺序或回退基线路径。
