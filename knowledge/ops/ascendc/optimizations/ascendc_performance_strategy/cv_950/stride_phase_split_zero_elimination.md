---
type: Optimization
title: "插零膨胀的等价计算按相位拆分子核，先与非连续读写代价对账"
description: "按步长相位拆分插零卷积，省去可消去的结构零计算。实数域等价须以正确的相位映射为前提，浮点累加顺序与特殊值传播须按原合同验证。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.precision, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/stride_phase_split_zero_elimination/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：插零膨胀的等价计算按相位拆分子核，先与非连续读写代价对账

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/stride_phase_split_zero_elimination.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

等价变换把输入按步长幂放大、并在放大后的特征图里交织插入零，再走常规稠密计算。当插入的结构零可按数值合同消去时，零参与计算在数学上不改变结果，但带来两项纯损耗：与零相乘的无效矩阵计算，以及膨胀数据的无效搬运。步长越大，膨胀倍率越高，损耗越重，耗时随步长急剧恶化。

真正决定有效计算位置的是核元素与输入元素的同余关系：只有位置同余的元素对才有非零贡献。据此按「被填充维度的模类」把核拆成若干子核，每个子核只覆盖一个相位，只与连续的有效数据相乘。相位索引正确时，子核之和在实数计算下与原膨胀方案等价。浮点累加顺序和特殊值仍须按原算子合同验收。

拆分收益必须与重排代价对账：

- 子核所需的输入与产出的结果在内存上不连续，输入要跳读、结果要跳写；
- 结果写回通路的最内轴通常不支持间隔写，一条原本整块写出的结果会被拆成多条指令，单指令有效吞吐可降到原来的几分之一；
- 因此数据块越小、有效计算占比越高时拆分正收益越大；数据块大到重排开销反超时净劣化，须回退膨胀方案。

候选搜索可从历史案例的形状分档开始：步长为 2 且卷积核较小时，优先试双维拆分；步长或卷积核较大时，优先试单维拆分，以控制相位组数和调度开销。这只决定试验顺序。固定输入、设备和精度合同，对照原插零路径、合法的单维拆分和双维拆分，分别比较重排、结果搬出和整算子耗时，再选净收益稳定的路径。

## 2. 性能问题模式

- 矩阵计算单元的有效算力占比低，且随步长增大单调恶化；有效计算占比的理论上限与步长幂成反比。
- 搬运量与有效数据量明显不成比例，打点图中可见大量零参与计算。
- 结果写回指令条数远多于逻辑上必要的条数，单指令处理字节数很小。
- 同形状下「膨胀方案与拆分方案」的耗时对比是判据本体；小数据块正收益、大数据块可能反转。

## 3. 正确性红线

- 准入门槛：核尺寸不小于步长且步长大于一，否则拆分无意义。
- 相位到输出的映射必须精确（输出位置 = 相位偏移 + 步长×索引），边界处索引越界项必须补零。
- 显式零乘可能传播 NaN 或无穷输入产生的 NaN。若原合同要求这样的传播，不能直接删零；应保留原路径或证明特殊值处理等价。
- 分段累加遵循「首段初始化、后续段累加」，相位专属的段长与首末段处理须逐相位推导。
- 片内重排要求被重排轴按对齐宽度对齐，否则首块、中间块、尾块无法切分，必须回退。
- 跨核协同（计算侧写中间缓冲、通知重排、重排后回通知）必须成对闭合，任何一侧遗漏都会死等或读脏。
- 重排必须与计算流水重叠，单独占流水会吃掉全部收益。
- 双维拆分时中间缓冲须成对分配，每两轮结果凑一次交叉重排，单独一份缓冲会丢结果。

## 4. 泛化条件

适用：存在插零或填充膨胀的等价实现，且核尺寸不小于步长、步长大于一；数据块规模让重排开销可被计算掩盖。

不适用：数据块很大、重排通路吞吐不足（实测净劣化）；写回通路对齐门槛不满足且无法调整布局。

边界：与 [discrete_permute_as_matmul](discrete_permute_as_matmul.md) 的分流——那条把置换本身改写成结构化矩阵乘；本条是把膨胀实现拆成不含零的子核组。与 [symmetric_matmul_triangle_compute_mirror](symmetric_matmul_triangle_compute_mirror.md) 的分流——那条靠对称性只算三角，本条靠同余关系剔除零。与 [source_axis_traversal_dedup](../vec_950/source_axis_traversal_dedup.md) 的分流——那条靠掩蔽跳过全掩蔽来源，本条靠重排结构让掩蔽与零本身消失。与 [strided_view_coarse_task](../vec_950/strided_view_coarse_task.md) 的分流——那条保留步长视图以守住粗粒度任务，本条主动重排布局换取连续存取。与 [nominal_block_long_edge_resplit（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/nominal_block_long_edge_resplit/strategy.md) 的分流——那条是块形二次切分与次级参数重算，与相位拆分正交。

## 5. 实施步骤

1. 判定准入：核尺寸与步长关系、数据块规模；预估有效计算占比上限与重排开销量级。
2. 列出原插零路径及合法的单维、双维候选。依据形状安排试验顺序，并用同一输入与精度合同筛选。
3. 逐相位推导有效位置集合、相位专属核长与首末段处理；写回索引按相位偏移重算。
4. 输入侧连续搬入片上再重排，并预加载下一轮、把重排与计算流水重叠。
5. 输出侧：只拆一维时按行直接写出；双维拆分时写中间缓冲、由向量侧重排后写出（对齐门槛不满足则回退）。
6. 中间缓冲成对分配；跨核通知成对闭合。
7. 对照原路径和合法拆分候选，分别记录重排、结果搬出及端到端耗时，并记录写回指令数与单指令字节数。

## 6. LLM 前置问题

步长与核尺寸分别是多少、是否满足准入？数据块规模多大、重排开销能否被计算掩盖？结果写回通路是否支持间隔写、被重排轴是否满足对齐门槛？跨核协同（写缓冲、通知、重排、回通知）是否具备闭环条件？是否有可用的交织类重排通路？

## 7. 验收标准

逐元素结果、尾块和特殊值符合原精度合同；记录各方案的重排、搬出和端到端耗时。仅在拆分净收益稳定时采用对应方案，劣化或无法保持原合同时回退。

## 检索卡（短卡）

动作：按相位将插零卷积拆为子核，省去可证明可消去的结构零乘法。
适用：存在插零或填充膨胀的等价实现，且核尺寸不小于步长、步长大于一；数据块规模让重排开销可被计算掩盖。
限制：浮点累加顺序和特殊值传播须满足原合同；不能证明删零等价时保留原路径。
范围：插零卷积的相位索引、子核累加与交织写回。
检索词：stride_phase_split_zero_elimination、sparsity_exploitation、wasted_work、write_traffic_amplification、cube_utilization、transaction_fill_ratio、transfer_count、write_traffic_bytes。
机会：矩阵计算单元的有效算力占比低，且随步长增大单调恶化；有效计算占比的理论上限与步长幂成反比。
代价：相位分组增加调度与非连续读写成本；重排抵消收益时回退。
