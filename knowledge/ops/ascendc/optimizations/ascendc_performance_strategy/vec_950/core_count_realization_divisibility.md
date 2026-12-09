---
type: Optimization
title: "分核粒度与核数的整除性——核数优势的兑现率"
description: "用均值与最忙核的工作量之比估算负载兑现率，并计入尾部和启动开销。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.tiling, topic.implementation.synchronization]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/core_count_realization_divisibility/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：分核粒度与核数的整除性——核数优势的兑现率

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/core_count_realization_divisibility.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

在实际启动核数上算平均负载（包含分到零工作量的核）。**兑现率 = 平均负载 ÷ 最忙核负载**，范围为 (0, 1]，越接近 1 越均衡；**负载放大倍数 = 最忙核负载 ÷ 平均负载**，是其倒数。无工作时沿用空任务路径，不计算比值。各单元成本近似相等时才用单元数代替负载。另记整除余数和每核头尾固定开销。

结构性取整：单元数除以核数向上取整后，各核分到「基数个单元」或「基数加一个单元」，多一个单元的那批核决定端到端时长，少一个单元的那批提前空转。整除性越差，兑现折损越大；单元粒度越粗（如整行不可分割），余数越难消化。

换算按轮次取整：两档核数下整块数同为两轮时，性能比应按轮次取整换算（而非直接用核数比）；最大计算轮数少一轮即大幅提升，收益呈台阶状——评价多核收益前先核对轮次整数效应。

两类处置：

- **切细单元**：最小单元还能再切时（如沿归约轴分段，段间有合法合并路径），切到兑现率接近一；单元数增加后头尾摊销自动改善，与主因部分自愈；
- **降分核粒度**：单元不可切时，把分核粒度降到对齐块级做均衡连续分配，把余数从「一个整单元」缩小到「一个对齐块」，并消除单尾核离群。

归因校验：对固定工作量，用候选 ÷ 基线的方向计算吞吐比。以「核数比 × 频率比 ×（候选兑现率 ÷ 基线兑现率）」估计均质计算吞吐变化，再单独核对固定开销、搬运及同步；同工作量的耗时比与吞吐比互为倒数。

## 2. 性能问题模式

- 核间负载离散度高且呈**双簇**（簇结构与分块参数精确对应），或出现**单尾核离群**（某个核的忙碌时间远低于均值）。
- 端到端比值明显低于核数比；用「最忙核任务量比」复核即可指出折损来源。
- 末段等待窗（最后一块计算结束到任务收尾）劣化而计算段本身不劣化——纯负载不均的信号。
- 首条搬入耗时明显长于稳态（含冷启动与流水预热），是固定头尾的量级来源；头尾绝对值不随核数变，但按每核单元数摊薄后的差异显著。
- 核数对比先由目标重复测量建立持平带，再按实际负载、计算/带宽瓶颈和启动同步成本预测缩放；不得直接把核数比作为端到端收益硬下限。
- 小 shape 反劣：源库「性能问题模式」的历史小形状实例中，20 核静态 2.44 μs、48 核静态 3.14 μs、48 核动态 5.16 μs，每块仅 476 字节。目标设备须重测归约同步与控制开销（见 [barrier_tax_core_count_scaling（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/barrier_tax_core_count_scaling/strategy.md)）。

## 3. 正确性红线

- 切开归约轴引入段间合并，必须保证合并语义与累加顺序可复现、与单核基线数值一致；要求数值可复现的模式须固定合并顺序或回退基线。
- 切分后的尾段不足整段时必须按剩余长度单独处理，不得复用整段参数。
- 掩码或填充区不得作为有效任务单元参与工作量与输出；只写真实行或列。
- 不允许为凑整除而缩小有效输出或跳过尾块——宁可尾核轻载，不能丢数据。
- 若改用「原子累加 + 多核写同一输出」来规避不均，须先确认首轮写者唯一、清零不承担掩码语义（呼应 [first_iteration_overwrite_no_atomic（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/first_iteration_overwrite_no_atomic/strategy.md)）。
- 分核决策不能只看核数或绑定比：归约与跨核同步点数量随核数增长，须一并计入预算（与 [barrier_tax_core_count_scaling（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/barrier_tax_core_count_scaling/strategy.md) 互引）。
- 未开双缓冲时不得为对齐牺牲核数：对齐改动会连带改变核数；若统一缓冲内因此新增尾块循环，每层循环都带同步代价。纯为凑核数引入外层循环（固定核数手动切块）可能不升反降。
- 小 shape 上的分核结论不得外推到大 shape 稳态。

## 4. 泛化条件

适用范围以规则批次和可均匀细分的 tile 为例。用实际活跃核和最慢核估算负载，等权近似需以目标剖析校准。参见[A3 分块与活跃核](../../../operators/aclnn/nn/matmul/transpose_batch_mat_mul.md)和[950 分配与负载模型](dispatch_workload_core_count_model.md)。

适用：最小可分单元数与核数不整除，或单元粒度粗于对齐块，且端到端由最忙核决定；工作量可再切分且有合法合并路径；另一维不足以铺满核（否则先补拆另一维更便宜）。

不适用：单元数已整除核数或粒度已细；切细引入的合并与同步代价超过兑现收益；计算主导场景（细切分只回收核数兑现率，不解决指令效率，收益上限另受指令层限制）。

边界：与 [weighted_varlen_block_partition（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/weighted_varlen_block_partition/strategy.md) 的分流——那条针对块代价**悬殊**（按代价加权分区），本条针对块代价齐一但**粒度与整除性**不对；两者可叠加（先加权分核，再用本条的粒度下限兜底），判据是「块间代价是否齐一」。与 [mn_multicore_partition（A3）](../cv_a3/mn_multicore_partition.md) / [mn_multicore_partition（950）](../cv_950/mn_multicore_partition.md) 的分流——那条是单元数**不足核数**时补拆一维以铺满核，本条是单元太粗导致核数**兑现不了**时切细粒度，方向相反；先区分单元数不足与静态分配不均，再用兑现率量化负载差距。与 [mixed_pipeline_tail_shaping](../cv_950/mixed_pipeline_tail_shaping.md) 的分流——那条压缩同一轮内末轮的拖尾，本条压缩跨核静态不均与逐单元摊销：拖尾出现在最后一轮内部走那条，拖尾由「少一个单元的核提前完成」造成走本条。

边界补充：为对齐调整块因子会连带改变核数；核数增加还会抬高同步点数量与多核启动开销（以目标设备实测为准）——两者须与兑现率、搬运连续性联合决策。开核轴决定核数上限，且与搬运连续性耦合；块数不足核数与块数超过核数的形态分流另见 [mn_multicore_partition（A3）](../cv_a3/mn_multicore_partition.md) / [mn_multicore_partition（950）](../cv_950/mn_multicore_partition.md) 与 [block_aspect_resplit_for_occupancy（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/block_aspect_resplit_for_occupancy/strategy.md)。

## 5. 实施步骤

1. 计算平均负载、最忙核负载与兑现率，单独记录整除余数与头尾耗时。按候选核数重新计算实际分配后，用同一定义复核兑现率。
2. 单元可切（归约轴有合法合并路径）时，切细到兑现率接近一；同时算清段间合并开销与尾段处理。
3. 单元不可切时，把分核粒度降到对齐块级，按块数做均衡连续分配；整除分配后余量平分不得增加轮数，换算系数按轮次取整。
4. 评估头尾：单元数增加后摊销自动改善，必要时再叠加热身或预热深度优化；核数增多时按主块加尾块组织，单核切归约轴时增大单核轴长以缓解写回段压力（另见 [explicit_cube_k_loop_control（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/explicit_cube_k_loop_control/strategy.md)）。
5. 对齐与核数联检：为对齐调整块因子时核对是否新增循环轮数——若新开多核不造成新一轮循环，或多出的循环轮数大于一半核数，才考虑采纳；统一缓冲两轴切分等价时只调统一缓冲因子不调核数，避免统一缓冲内尾块循环的同步代价。
6. 扫描块数相对可用核数的关系，联合选择是否切 K、M/N 块形与主尾轮任务分配；按目标核数阈值、均衡率、尾部成本和端到端时间判定，不复制来源块宽或固定核数窗口（配套 [core_target_judgement_gap（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/core_target_judgement_gap/strategy.md)、[block_aspect_resplit_for_occupancy（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/block_aspect_resplit_for_occupancy/strategy.md)）。
7. 用第 1 节的吞吐比模型做闭环校验，按同一方向对照实测，同时检查头尾、搬运和同步耗时。跨版本偏差须在相同负载、频率和测量口径下定位。
8. 若仍不达标，转指令层优化，不要在分核粒度上继续榨。

## 6. LLM 前置问题

单元数与核数的整除余数是多少？最忙核与平均单元数之比？头尾固定开销占比与每核摊销比？切分单元是否有合法合并路径与精度风险？该路径的最终上限是否在指令层而非分核层？核数增加时同步点数量与每块数据量变化多少？对齐改动是否连带改变核数或新增循环轮数？

## 7. 验收标准

核间负载离散度、末段等待和目标 kernel 时间按预测改善，精度与可复现性回归通过。跨版本和跨核数先重测持平带，按计算/带宽/同步模型解释缩放；小 case 与大 shape 分列。均衡改善而总耗时无收益时不保留。

## 检索卡（短卡）

动作：固定实际启动核数，用平均工作量除以最忙核工作量估算负载兑现率，平衡时为 1；反过来是最重核负载放大倍数。只在各工作单元成本近似相同时用块数代替工作量。结合实际活跃核、任务余数和头尾时延评估重新分核是否值得。
适用：最小可分单元数与核数不整除，或单元粒度粗于对齐块，且端到端由最忙核决定；工作量可再切分且有合法合并路径；另一维不足以铺满核（否则先补拆另一维更便宜）。
限制：切开归约轴引入段间合并，必须保证合并语义与累加顺序可复现、与单核基线数值一致；要求数值可复现的模式须固定合并顺序或回退基线。
范围：多核工作块粒度、实际启核和余数覆盖。
检索词：core_count_realization_divisibility、block_granularity_alignment、fixed_per_operation_cost、tail_core_idle、task_imbalance、task_granularity_mismatch、core_load_imbalance、head_tail_overhead、tail_idle_time。
机会：核间负载离散度高且呈**双簇**（簇结构与分块参数精确对应），或出现**单尾核离群**（某个核的忙碌时间远低于均值）。
代价：分核决策不能只看核数或绑定比：归约与跨核同步点数量随核数增长，须一并计入预算（与 [barrier_tax_core_count_scaling（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/barrier_tax_core_count_scaling/strategy.md) 互引）。
