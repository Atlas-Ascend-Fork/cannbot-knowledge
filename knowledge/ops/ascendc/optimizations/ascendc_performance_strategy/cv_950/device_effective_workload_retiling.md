---
type: Optimization
title: "设备侧按有效工作量重分核"
description: "按设备侧有效工作量重划未认领任务，使用一致的计划发布和空任务合同。"
tags: [task.optimization, topic.implementation.pipeline, topic.tiling, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/device_effective_workload_retiling/strategy.md
  role: supporting
created_at: "2026-12-02T06:22:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：设备侧按有效工作量重分核

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/device_effective_workload_retiling.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

名义形状只是上界。稀疏、掩码、有效长度、跳零等机制会让某些块的乘加次数远低于名义值，甚至为零。host 在选 tiling 与分核时看不到这些信息，若按名义量均分，实际负载就会倾斜：拿到大量空块的核早早结束，拿到密集块的核成为瓶颈。

处置方式是把工作量估计从 host 挪到设备侧：设备在解码阶段就能算出每块的有效规模，据此重新划分或修正分核比例。这与按代价加权分核是同一族的手段——都要求先有一个可信的工作量函数；区别在于权重来自设备侧的动态信息而非 host 侧的静态形状。

## 2. 性能问题模式

核间实际完成时间离散度大，而名义块数却是平均的；剖析显示部分核的有效计算量远低于名义量。仅看到核空闲不能直接归因：若空块来自数据分布而非机制（例如输入本身随机稀疏），设备侧的有效工作量同样可以算，这条依然成立；但若根本不存在名义与实际的差别，重推没有收益。典型实例：分组列表的随机性使名义工作量远大于有效工作量——列表顺序与分布越不随机，按名义量分核的倾斜越重。

## 3. 正确性红线

- 有效工作量的判据必须与计算路径实际使用的判据**完全一致**，否则会算出与实际不符的负载。
- 重推只改变「谁算哪块」与循环边界，不得改变任何块的数值结果。
- 分区必须完整覆盖且不重不漏，空块按原输出、特殊值和握手合同处理；只有原语义要求时才填零。迁移仅限未开始且可重新归属的任务。
- 设备侧重推引入的额外标量开销必须计入收益核算。

## 4. 泛化条件

适用：存在使名义与实际工作量脱节的机制、设备侧能算出有效工作量、分区方式允许重划。不适用：名义量与实际量一致、设备侧算不出有效量，或重推的标量开销超过均衡收益。

边界：本条与 [weighted_varlen_block_partition（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/weighted_varlen_block_partition/strategy.md) 同族而不同层，分界在工作量函数的来源与精度——本条取设备侧解码阶段算出的动态有效工作量（由裁剪/掩码/跳零决定，host 结构性不可知），后者取 host 侧离线实测的静态权重表（代价须能近似为变动维长度的一元函数）；二者适用前提互斥成对偶，不宜合并，host 可静态建模时用后者，只能由设备侧算出时用本条。

## 5. 实施步骤

1. 确认存在名义与实际脱节的机制，并量出核间实际负载的离散度。
2. 在设备侧实现有效工作量的计算，判据与计算路径保持一致。
3. 由单次共享发布或相同稳定输入的确定性算法生成边界。生产、消费和归并都采用同一代计划；保留原调度作回退，不能局部混用两份计划。
4. 核对分区完整覆盖且不重不漏，数值结果与改动前一致。
5. 固定其它条件做同口径 A/B，比较核间完成时间离散度、重推标量开销与目标 kernel 时间。

## 6. LLM 前置问题

名义与实际工作量的差距来自哪个机制？有效工作量的判据是否与计算路径一致？空块怎么处理？分区是否完整覆盖？设备侧重推的标量开销有多大？

## 7. 验收标准

数值结果不变、分区完整、空块处理明确；核间完成时间离散度下降、目标 kernel 同口径实测改善（已扣除重推开销）。若均衡改善但总时长无变化，不保留。整网口径：多流抢占会叠加进整网表现，优化优先级按整网排定；整网收益按构成逐项列清单，不与单算子收益混同。

## 检索卡（短卡）

动作：用设备已知有效工作量制定一致的未开始任务分区。
适用：掩码、稀疏或变长使名义分配与实际成本明显不符。
限制：计划按代共享或确定性一致，完整互斥覆盖；空任务保留原合同。
范围：动态任务归属，固定每块计算。
检索词：device_effective_workload_retiling、设备侧分核、有效工作量、计划发布。
机会：最慢核实际工作远超中位数。
代价：读取判据、建表、发布和等待可能抵消长尾收益。
