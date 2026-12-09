---
type: Optimization
title: "不可再分单元的余数双簇不均与尾核关键路径判据"
description: "针对不可再分单元的核间余数双簇不均，调整分核映射以缩短最重尾核的关键路径耗时。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.tiling, topic.implementation.synchronization, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/indivisible_unit_remainder_cluster/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：不可再分单元的余数双簇不均与尾核关键路径判据

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/indivisible_unit_remainder_cluster.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

当分核的最小单元不可再分（例如按窗口、按行、按块）且按单元数做均匀分配、单元数与有效核数不整除时，分配结果呈"双簇"结构：一部分核分到向下取整的单元数，其余核分到向上取整的单元数，两簇每核单元数相差一个。在单元代价近似相等且轻簇非空时，可用两簇单元数之比解释负载差异；仍须用完成时刻判断尾簇是否处在关键路径。实测中该比值可与理论式精确闭环（不均衡度与两簇比吻合到千分位），是判定"不均来自余数结构而非负载本身差异"的强证据。

在单元等成本、核性能相同且布局成本不变的模型中，最重核至少分到 ceil(N/P) 个单元。已达该下界时，仅重新分配单元不能降低最大单元数。实际耗时还受访存、核间差异和同步影响；可在保持合法分配的前提下比较重新布局、单元细化或按工作量加权。

剔除尾核后统计差异变小，只说明差异集中于少数核。即使尾核只多一个单元，也可能延长整批完成时间。例如 65 个等成本单元均分给 64 个核时，一个核做两次，其余各做一次；若下游必须等待全部结果，第二次计算可能处在关键路径。应测各核完成时刻、下游等待和端到端耗时，并用保持工作量与精度合同不变的对照判断投入价值。

历史案例在分块体量从 64 变为 65 时，单次耗时从 0.435 μs 增至 0.635 μs。整除点用来选择对照样本，实际是否出现阶跃以目标采样为准。

## 2. 性能问题模式

- 负载直方图呈两簇，簇间比精确等于两簇每核单元数之比。
- 尾核与主簇差恰好等于一个单元的工作量（一个迭代、一个窗口）。
- 不均衡度很高但剔除尾核后骤降；核数扫描中该现象在两版本同比存在（属分核特性而非版本差异）。
- 重分配后最慢核耗时不变。
- 判据：设有效核数为 P、总单元数为 N。令 q=floor(N/P)、r=N mod P，则均匀分配下 r 个核各处理 q+1 个单元，其余核各处理 q 个。r=0 只排除由分配余数引起的不均衡。实际拖尾以完成时间差为准，q=0 时不计算簇间比。
- 粒度跨过整除点出现耗时阶跃：分块体量从六十四增到六十五时，单次耗时由零点四三五微秒升到零点六三五微秒（增约百分之四十六）。

## 3. 正确性红线

- 装箱不得拆散不可再分单元（除非该单元的归约可合并）。
- 尾核提前完成的汇聚等待不增耗的前提是无跨核依赖链；有依赖时必须保留等待。
- 单元内部二次切分时，边界条件与尾块处理须与原始切分等价。

## 4. 泛化条件

适用范围限于成本可比的独立任务。按商与余数给实际参与核划分完整区间，区分较重任务组和逻辑尾核，实测最重核耗时。参见[A3 商余数划分](../../../operators/aclnn/nn/quant/group_quant.md)和[950 余数分组](balanced_remainder_row_partition.md)。

适用：分核最小单元不可再分、单元数与核数不可整除的多核划分。

不适用：单元可自由细分且细分无代价；或单元工作量差异主导不均衡。

边界：与 [core_count_realization_divisibility](core_count_realization_divisibility.md) 的分流——那条做整除性对齐与单元细分（策略空间层面），本条给出余数双簇的解析式与不均衡上界，以及"尾核是否拖累关键路径"的投入判据。与 [core_target_judgement_gap（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/core_target_judgement_gap/strategy.md) 的分流——那条处理核数目标约束的判据缺口与块粒度反噬；本条处理单元不可再分这一硬边界下的余数结构。与 [weighted_varlen_block_partition（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/weighted_varlen_block_partition/strategy.md) 的分流——那条假设单元可加权、连续区间可调；本条处理"不可再分"前提，判据是重分配无收益时须转入单元细化或装箱。

## 5. 实施步骤

1. 统计单元数与核数，算余数并预测双簇结构与簇间比。
2. 对照实测负载直方图，确认不均衡来自余数结构。
3. 算关键路径下界（单元数除以核数的向上取整），判断纯重分配是否有收益。
4. 无收益时选一条路：单元内部再切一层增加单元数，或按每单元工作量贪心装箱。
5. 尾簇核优先补足；有跨核依赖时保留汇聚等待。
6. 复测不均衡度与最慢核耗时（只看前者不算达标）。
7. 在整除点两侧重复采样，比较最慢核完成时刻、下游等待和端到端耗时；区分余数分配、其他瓶颈与运行噪声。

## 6. LLM 前置问题

最小单元是否可分，代价是否近似相等？余数能否解释负载分布？最慢核何时完成，下游是否在等待它？更改分配或细分后，端到端变化是否超过噪声？

## 7. 验收标准

输出和尾块满足原合同。记录各核完成时刻、下游等待及整批耗时，确认尾核是否限制关键路径。仅当对照表明这些指标有稳定改善时采用优化；否则保留原分配。整除仅排除按单元数分配产生的余数差异。

## 检索卡（短卡）

动作：不可再分单元的余数双簇不均与尾核关键路径判据。
适用：成本可比的独立任务。
限制：装箱不得拆散不可再分单元（除非该单元的归约可合并）。
范围：按不可分单元分核后的余数分布与关键路径诊断。
检索词：indivisible_unit_remainder_cluster、work_partition_balancing、task_imbalance、tail_core_idle、core_load_imbalance。
机会：余数导致尾核负载偏重，且时间线与对照确认下游在等该核。
代价：细分或重新分配可能增加调度、访存或归并成本。
