---
type: Optimization
title: "长 VF 依赖链适度拆分，换取独立调度机会"
description: "整链融合受串行依赖或寄存器压力限制时，链越长越不一定快。把链分成两段，在语义清晰、依赖稀疏的位置增加一次片上中转，使每段串行长度与活跃寄存器下降，获得独立调度/重叠机会；双发射是编译器/硬件结果，不是手工 API。边界是分段点必须完整传递依赖，同址 Store→Load 的可见性/保序须重新证明，中转成本可能抵消收益；不能套用固定指令数阈值，须实测。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/a5/vf_chain_split_dual_issue/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：长 VF 依赖链适度拆分，换取独立调度机会

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/vf_chain_split_dual_issue.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

把整条后处理链融合进一个 VF 通常能删除 UB staging，但融合不是越长越好。长链带来两个上限：

- 串行依赖：链上相邻指令有数据依赖，硬件只能按顺序执行，独立指令不足以填满发射槽；
- 寄存器压力：链上同时存活的中间值增多，超过预算后 spill，收益反转为劣化。

改造是把链分成两段，在允许的位置增加一次片上中转（UB 或寄存器块），使两段各自拥有更短的依赖链和更小的活跃寄存器集合，从而获得独立调度/重叠的机会。分段点必须由依赖结构与寄存器证据决定，而不是「超过十条指令就拆」这类阈值。双发射是编译器与硬件的行为，不能通过某个 API 手工开启；能做的只是暴露无依赖指令、控制链长与活跃集合。

反事实：整链融合时，串行依赖贯穿全链、活跃值最多；拆成两段后，每段的串行长度与峰值下降，但多一次片上中转。

边界：分段增加一次中转的读写与同步，可能抵消调度收益；同一 VF 内同址 Store→Load 的可见性与保序要求存在张力，必须重新建立调用边界与保序。拆分还会增加代码体积与分支。是否拆分只能由目标编译/trace 与实测决定。

## 2. 性能问题模式

- 整链融合后反汇编显示长串行依赖，发射槽有空隙。
- 寄存器峰值接近上限，出现 spill/reload。
- 链上存在天然的两段结构（如「统计/归一化」与「变换/写出」），段间只有一个中间值。
- 融合版本不比分段版本快，或只在部分 shape 上快。

反向判据：链本身很短、依赖稀疏、寄存器充裕，则拆分只会增加中转开销。

## 3. 正确性红线

- 分段点的数据依赖必须完整：第二段需要的所有中间值都在中转中，不能依赖第一段未写出的寄存器残留。
- 同一 VF 内 Store→Load 的可见性与保序必须按目标模型重新证明；不能假定写入立即可见。
- 两段的 mask、tail、地址与舍入语义必须与整链一致；分段不能改变数值路径。
- 分段增加的片上中转必须有明确生命周期，不能被其他消费者覆盖。
- 拆分后的代码体积、分支与 I-cache 影响必须计入；不能只看单段指令数。
- 双发射/重叠是结果而不是保证；验收以实测为准，不能把「拆了就该快」当成结论。

## 4. 泛化条件

适用：

- 整链融合受串行依赖或寄存器压力限制。
- 链上存在语义清晰、依赖稀疏的分段点。
- 分段中转的成本可被调度收益覆盖。

不适用 / 需退回：

- 链很短、依赖稀疏、寄存器充裕。
- 分段点会引入昂贵的跨阶段同步或可见性问题。
- 中转成本高于收益。

与 [RegTensor 驻留的后处理链](ub_compute_chain_regtensor_residency.md) 的分流：后者追求整链驻留；本条是它的受控反向候选——当驻留导致 spill 或串行过长时主动分段。与 [vf_register_peak_path_split](vf_register_peak_path_split.md) 的分流：后者按 shape/模式拆路径以降低峰值；本条改变链的分段边界。与 [instruction_cache_prefetch](../cv_950/instruction_cache_prefetch.md) 的分流：后者处理取指停顿；本条处理依赖与寄存器。

## 5. 实施步骤

1. 用反汇编/trace 确认串行依赖长度与寄存器峰值、是否 spill。
2. 找出依赖稀疏、只有一个中间值的候选分段点。
3. 实现两段版本，显式建立片上中转与保序/可见性。
4. 保持两段的 mask、tail、舍入与整链一致。
5. 对比整链、两段、不同分段点的指令数、spill、时间线与端到端。
6. 若收益不成立，回退整链并记录原因。

## 6. LLM 前置问题

整链的串行依赖与寄存器峰值是多少、是否 spill？候选分段点在哪里、段间传递什么？同址 Store→Load 的可见性如何保证？中转成本多大？是否只是部分 shape 受益？

## 7. 验收标准

目标 shape 上串行长度/峰值下降、spill 消失或减少，端到端改善；输出与整链逐字节一致；tail、mask、可见性与多 shape 全部覆盖。若中转成本抵消收益，保留整链融合。

## 检索卡（短卡）

动作：长 VF 依赖链适度拆分，换取独立调度机会。
适用：整链融合受串行依赖或寄存器压力限制。
限制：分段点的数据依赖必须完整：第二段需要的所有中间值都在中转中，不能依赖第一段未写出的寄存器残留。
范围：长 VF 数据依赖链拆分及独立发射窗口。
检索词：vf_chain_split_dual_issue、dependency_chain_shortening、dependency_stall、register_spill、instruction_overhead、dependency_stall_time、register_spill_events、kernel_duration。
机会：整链融合后反汇编显示长串行依赖，发射槽有空隙。
代价：拆分可能增加 VF 调用、段间读写和同步；没有独立工作可重叠时保留原 VF。
