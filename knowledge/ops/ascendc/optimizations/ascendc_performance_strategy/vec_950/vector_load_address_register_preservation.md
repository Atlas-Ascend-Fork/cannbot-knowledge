---
type: Optimization
title: "保住向量访存的地址寄存器路径，把单体内的标量派生计算外提"
description: "向量访存有两条路径：地址由编译期可解析的地址寄存器提供时走短延迟指令；一旦向量单体内混入逐元素都要用的标量派生量（倒数、非线性系数、行不变量的即时计算），或承载这些量的参数结构被频繁改动，编译器无法把它们归纳成地址寄存器序列，访存就退化为'逐次标量算址加持的长延迟访存'。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.implementation.synchronization]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/a5/vector_load_address_register_preservation/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：保住向量访存的地址寄存器路径，把单体内的标量派生计算外提

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/vector_load_address_register_preservation.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

向量访存有两条路径：地址由编译期可解析的地址寄存器提供时走短延迟指令；一旦向量单体内混入逐元素都要用的标量派生量（倒数、非线性系数、行不变量的即时计算），或承载这些量的参数结构被频繁改动，编译器无法把它们归纳成地址寄存器序列，访存就退化为"逐次标量算址加持的长延迟访存"。

代价是单条访存指令耗时成倍上升，向量段之间的并行度同步下降；且这种劣化只在反汇编层面可见，靠读代码很难定位。

改造是把与地址、循环无关的标量与非线性计算上提到单体外（或提前算好放进调用方传入的参数块），让单体内只剩下基址与步进的可解析结构；同时避免无谓改动参数结构，防止编译期常量性丢失（仅增删一个成员就足以翻转优化结果）。

反事实：不做则每次访存都多付成倍的周期，劣化随标量杂项增多而放大。


边界：外提的量必须与循环无关（或按块重算）；外提后参数块结构一旦改变，必须重新确认编译期可解析性；这是编译器行为，须用反汇编确认而不能靠推测。

## 2. 性能问题模式

- 反汇编里出现逐次标量算址的长访存，而没有地址寄存器加持的短访存。
- 同一段代码在不同版本或不同参数结构下耗时差数倍。
- 向量段指令数不变而指令级并行度极低。
- 改动仅涉及数据成员增删，却引起大范围性能变化。
- 源库「性能问题模式」的历史实例：窄位宽向量段改走向量加载与地址寄存器后，吞吐约从 48 增至 65 B/周期，耗时从约 1357 降至 997 周期。目标设备须用相同采样口径和指令路径重测。

## 3. 正确性红线

- 外提的量必须与循环无关，或按块重算。
- 外提后地址计算与掩码边界必须重算。
- 不得因外提改变读写顺序与依赖关系。

## 4. 泛化条件

适用：向量段访存密集、单体内混有标量派生计算，且性能与预期不符的任意算子。

matmul 家族的迁移路径：量化矩阵乘与矩阵乘融合尾段的向量段（按行 scale、量化参数地址推进、归一化尾段的行内标量系数）把标量派生量外提到参数块或前一段，保住访存路径。

不适用：访存本身受带宽限制（此时指令延迟不是主要矛盾）。

分流：与 [vector_register_address_arithmetic（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/a5/vector_register_address_arithmetic/strategy.md) 是同一问题的两种处置——那条主动用向量寄存器承载地址增量，本条被动保住编译器提取地址寄存器的条件，两条须互引；与 [compiletime_matmul_tiling_specialization（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/compiletime_matmul_tiling_specialization/strategy.md) 相邻，都涉及参数结构的编译期可解析性；与 [scalar_loadstore_spill_elimination（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/scalar_loadstore_spill_elimination/strategy.md) 分流，那条针对标量指令与寄存器溢出，本条针对访存指令选路。

## 5. 实施步骤

1. 对可疑向量段做反汇编，确认访存指令形态（有无地址寄存器）。
2. 列出单体内与地址、循环无关的标量派生计算。
3. 上提到单体外或参数块，保持参数结构可静态寻址。
4. 反汇编复验访存指令形态与指令级并行度。
5. 回归端到端。

## 6. LLM 前置问题

访存指令当前走哪条路径（反汇编确认过吗）？单体内有哪些可外提的标量或非线性计算？参数结构近期是否增删过成员？外提后由谁提供这些量？

## 7. 验收标准

访存指令回到短延迟路径（反汇编证据）；向量段指令级并行度与并行度同步恢复；端到端改善；结果一致。

## 检索卡（短卡）

动作：保住向量访存的地址寄存器路径，把单体内的标量派生计算外提。
适用：向量段访存密集、单体内混有标量派生计算，且性能与预期不符的任意算子。
限制：外提的量必须与循环无关，或按块重算。
范围：VF 访存地址寄存器与循环外标量地址派生。
检索词：vector_load_address_register_preservation、loop_invariant_hoisting、scalar_overhead、capability_gap、latency_distribution、throughput_ratio_vs_ceiling、performance_step_change、regression_check。
机会：反汇编里出现逐次标量算址的长访存，而没有地址寄存器加持的短访存。
代价：外提地址派生延长地址值活跃期，可能增加寄存器压力；动态偏移不能安全复用时保留原路径。
