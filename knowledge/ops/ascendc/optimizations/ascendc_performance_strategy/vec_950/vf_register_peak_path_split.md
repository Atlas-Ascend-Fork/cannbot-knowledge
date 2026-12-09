---
type: Optimization
title: "按 shape/模式拆分 VF 路径，降低寄存器峰值"
description: "同一 VF 路径同时服务小 R 与大 R 时，只有大 R 需要的中间量与逻辑会抬高整条路径的活跃寄存器集合，小 R 也承担峰值，导致 spill/reload。按 shape/模式拆分路径，把大 R 专用中间量与逻辑移出小 R 路径或缩短活跃区间，降低当前路径峰值。边界是不能从变量数推断溢出，必须有编译/trace 证据；拆分增加代码体积与分支，峰值未超预算时只增开销；路由只能依赖可冻结 shape/模式/dtype。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.precision, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/a5/vf_register_peak_path_split/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：按 shape/模式拆分 VF 路径，降低寄存器峰值

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/vf_register_peak_path_split.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

同一条 VF 路径常同时服务小 R 与大 R 两类形状。大 R 才需要的中间寄存器、展开变量和分支逻辑，如果留在统一路径里，会抬高整条路径的活跃寄存器集合：小 R 本来用不到这些值，却仍要承担峰值，导致 spill/reload 或占用本可留给并行迭代的寄存器。

改造是按 shape/模式拆分路径：把只有大 R 才需要的中间量与逻辑移到单独路径，或缩短它们在原路径中的活跃区间，使当前路径的寄存器峰值下降、spill 减少。两条路径共享同一数学合同，只在寄存器组织上不同。

反事实：统一路径时，所有形状按最大活跃集合分配寄存器；拆分后，小 R 路径的峰值下降，可能获得更多并行或更少 spill。

边界：不能从源码变量数量直接推断溢出，也不能把「寄存器溢出」与 mask/predicate 资源混为一谈；必须看目标编译或 trace。拆分增加代码体积与分支，可能带来 I-cache 压力；如果峰值本来就未超预算，拆分只增加开销。阈值必须实测，不能按形状名硬编码。

## 2. 性能问题模式

- 小 R 形状上也出现 spill/reload，或寄存器占用接近上限。
- 统一路径中包含只有大 R 才走到的宽中间量与分支。
- 拆分后小 R 路径的峰值下降，端到端改善。
- 大 R 路径与小 R 路径的最优展开度/并行度不同。

反向判据：两条路径的活跃集合几乎相同，或峰值未超预算，则拆分无收益。

## 3. 正确性红线

- 两条路径的数学语义、舍入、特殊值与 tail 行为必须完全一致；拆分不能改变数值路径。
- 路由判据只能依赖可冻结的 shape/模式/dtype，不能依赖运行期数据值。
- 被移出小 R 路径的中间量，不能在大 R 路径中丢失或未初始化。
- 活跃区间缩短后，寄存器复用的生命周期必须覆盖所有消费者。
- 代码体积、分支与 I-cache 影响必须计入；不能只看单路径指令数。
- 峰值判定必须有编译/trace 证据，不能凭变量数或直觉。

## 4. 泛化条件

适用：

- 同一 VF 路径服务差异明显的 shape/模式，活跃集合不同。
- 小 R 路径因大 R 的中间量而峰值过高或 spill。
- 拆分后两条路径仍可共享稳定的数学合同。

不适用 / 需退回：

- 两条路径活跃集合接近。
- 峰值未超预算，拆分只增加开销。
- 路由判据依赖数据值或无法冻结。

与 [vf_chain_split_dual_issue](vf_chain_split_dual_issue.md) 的分流：后者在单一路径内改变链的分段边界；本条按 shape/模式拆成不同路径。与 [simt_launch_bound_reg_spill_budget（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/a5/simt_launch_bound_reg_spill_budget/strategy.md) 的分流：后者调线程数与每线程寄存器预算；本条调 VF 路径的活跃集合。与 [RegTensor 驻留的后处理链](ub_compute_chain_regtensor_residency.md) 的分流：后者追求整链驻留；本条在驻留导致峰值过高时按路径拆分。

## 5. 实施步骤

1. 用编译/trace 确认各 shape 的寄存器峰值与 spill。
2. 找出只在大 R 才需要的中间量与逻辑，标出活跃区间。
3. 拆出独立路径或缩短活跃区间，保持数学合同一致。
4. 定义只依赖 shape/模式/dtype 的路由判据。
5. 验证两条路径的 tail、特殊值、非对齐与多 shape。
6. 比较峰值、spill、代码体积与端到端；确认小 R 不因分支变慢。

## 6. LLM 前置问题

各 shape 的峰值与 spill 证据是什么？哪些中间量只在大 R 需要？拆分后小 R 峰值下降多少？路由判据是否只依赖可冻结信息？代码体积/I-cache 影响多大？

## 7. 验收标准

目标 shape 上峰值下降、spill 减少或消失，端到端改善；两条路径输出逐字节一致；tail、特殊值与非对齐全部覆盖；大 R 路径不退化。若峰值未超预算或拆分无收益，回退统一路径。

## 检索卡（短卡）

动作：按 shape/模式拆分 VF 路径，降低寄存器峰值。
适用：同一 VF 路径服务差异明显的 shape/模式，活跃集合不同。
限制：两条路径的数学语义、舍入、特殊值与 tail 行为必须完全一致；拆分不能改变数值路径。
范围：不同形状的 VF 路径划分及寄存器活跃峰值。
检索词：vf_register_peak_path_split、register_pressure_management、register_spill、shape_sensitivity、register_spill_events、onchip_footprint、performance_step_change。
机会：小 R 形状上也出现 spill/reload，或寄存器占用接近上限。
代价：活跃区间缩短后，寄存器复用的生命周期必须覆盖所有消费者。
