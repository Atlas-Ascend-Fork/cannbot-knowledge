---
type: Optimization
title: "减少 K 分段以降低逐段部分和交接流量"
description: "比较更长 K 段对逐段部分和交接的影响，并按实际布局和并行度重新计账。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/ksplit_segment_intermediate_traffic/strategy.md
  role: supporting
created_at: "2026-12-02T06:22:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：减少 K 分段以降低逐段部分和交接流量

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/ksplit_segment_intermediate_traffic.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

矩阵计算侧按基本块流水，归约方向切成很多段，每段产出一份部分和，向量侧必须逐段累加。于是向量侧的累加次数、以及为此重复搬入的中间结果量，都按段数成比例放大；矩阵计算侧本身的工作量并不随段数变化，多出来的是两侧交接与回收的流量。

在容量和并行度允许时减少 K 段数、增大单段长度，分别量出向量侧搬入与计算量是否下降，确认 Cube 的总计算和权重搬运语义不变。段长由目标结果缓冲、部分和精度和任务均衡决定，不照搬来源段数。

反事实：不合并段则向量侧为每段重复搬运与累加，开销随段数线性增长，归约方向越长越吃亏。注意这与「减小单次搬运量以保带宽」是相反方向的力，需要与搬运体量下限一起定档。

边界：段数减少受片内容量限制——段长加倍后单段中间结果更大，容量与对齐要同时满足；该结论以矩阵计算侧访存与计算量不变为前提，若合并段改变了矩阵计算本身的工作量，账要重算；量化场景下段长还受量化组粒度约束。

## 2. 性能问题模式

- 向量侧搬入量与计算量随归约方向长度（段数）线性增长，而矩阵计算侧指标不变。
- 向量侧流水图上是「搬入、累加」短序列重复很多次。
- 只有每段部分和的实际读写量近似不变时，向量流量才可能随段数近似下降；Cube 侧工作量必须另外实测。

## 3. 正确性红线

- 改变分段可能改变浮点累加顺序，须按原精度和确定性合同验收。原合同要求位级一致时不能用容差替代。
- 段长变化后各段偏移与尾段处理必须重算，含最后一段不足长的情形。
- 分别求 Cube 输入、部分和输出及其在途槽的实际对齐峰值，保证发布和回收时序。逐组量化时保留原分组语义；不足一段的尾部仍按实际 K。

## 4. 泛化条件

适用：两侧流水都需要消费中间结果的矩阵计算融合算子。

matmul 家族的迁移路径：量化矩阵乘的逐块反量化——段划分直接决定缩放参数的重读与累加次数；分组矩阵乘的组内部分和回收；矩阵乘的切分部分和回收，与 [carry_layer_online_partial_merge](carry_layer_online_partial_merge.md) 的在线合并配合。

不适用：单向流水、无中间结果回收；归约方向太短，只有一段。

分流：减少部分和份数的容量闸门见 [atomic_gated_reduction_axis_split（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/atomic_gated_reduction_axis_split/strategy.md)；缓冲维度消减见 [intermediate_buffer_dimension_elision](intermediate_buffer_dimension_elision.md)；交接次数的一般化削减见 [cv_handoff_count_batching（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/cv_handoff_count_batching/strategy.md)，本条讲的是「段数放大流量」这一比例关系；与搬运体量下限的取舍见 [transfer_burst_volume_double_sided_window](../vec_950/transfer_burst_volume_double_sided_window.md)。

## 5. 实施步骤

1. 数出当前段数、向量侧累加次数与中间结果搬入量。
2. 在容量与对齐允许范围内加大单段长度、减少段数。
3. 复核矩阵计算侧访存与计算量不变，确认收益来源是交接粒度。
4. 与搬运体量下限一起校档，确认没有把带宽打不满。
5. 同口径测部分和字节、向量累加次数、Cube 输入与利用率、总时间。并行度、容量或精度不满足，或流量改善而总时间无净收益时用原分段。

## 6. LLM 前置问题

当前段数多少？向量侧累加次数与中间结果搬入量各多少？段长加倍后单段中间结果多大，容量与对齐是否满足？矩阵计算侧访存与计算量是否真的不变？是否与最小搬运量下限冲突？

## 7. 验收标准

向量侧搬入量与计算量随段数同比例下降；矩阵计算侧指标不变；端到端下降；精度与确定性通过。

## 检索卡（短卡）

动作：扫描合法的较长 K 段以降低逐段部分和交接流量。
适用：每段发布部分和，向量侧反复读入和累加构成可测瓶颈。
限制：量化组、精度和确定性、尾 K、槽峰值以及并行度都须满足原合同。
范围：K 分段与部分和交接粒度。
检索词：ksplit_segment_intermediate_traffic、部分和、K 段、向量搬入。
机会：部分和字节与交接次数随段数升高。
代价：更长一段会增加 Cube 面板容量并可能降低并行度。
