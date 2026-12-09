---
type: Optimization
title: "折叠算术指令以减少中间指令与依赖"
description: "仅以目标支持的融合/折叠指令替换对应算术序列；先确认允许的舍入语义。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.precision, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/vector_arithmetic_fused_instruction/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：折叠算术指令以减少中间指令与依赖

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/vector_instruction_fill_and_fold.md#L44)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅以目标支持的融合/折叠指令替换对应算术序列；先确认允许的舍入语义。

## 2. 性能问题模式

本策略对应的候选瓶颈模式：slow_instruction_throughput, instruction_overhead。这些是来源覆盖的候选症状，不证明当前原因成立。先用当前采集产物定位对应的源码位置；若症状来自其他独立原因，按实际原因选择策略。

## 3. 正确性红线

- 融合前后的舍入、溢出、特殊值及尾掩码必须满足现有精度合同。


## 4. 泛化条件

- 目标重载支持当前 dtype、掩码及向量形状，并能把基线算术序列变成更短指令序列，且精度合同允许融合的舍入语义。
- 要求逐位保持两次舍入、溢出或特殊值处理不同，或尾块重载不合法时保留原算术。

使用 AscendC::MulAddDst 时，按[融合乘加合同](../../../apis/simd_api/basic_api/memory_vector_compute/composite_compute/mul_add_dst.md)核对 UB dtype、地址和掩码重载。按[融合舍入案例](../../../runbooks/precision/muladddst_fma_golden_mul_add.md)区分融合一次舍入和分步舍入，并用当前算子的精度合同验收。

## 5. 实施步骤

1. 绑定当前基线、采集和源码位置，确认实际原因与本策略核心动作对应。
2. 将本策略核心动作映射到目标代码/API：仅以目标支持的融合/折叠指令替换对应算术序列；先确认允许的舍入语义。
3. 仅实现本条和保证正确性必需的联动，固定其他独立开关；保留原路径用于对照和回退。
4. 在边界 case 上验证覆盖、精度与生命周期，再采集直接观测量：instruction_count, vector_instruction_count, kernel_duration；这些观测量需结合具体改法选择，不能只报总时。
5. 使用同一正式口径比较目标耗时与噪声，逐项记录实现偏差、未知项和回退；组合试验另立记录。

## 6. LLM 前置问题

融合前后在哪一步舍入？乘加溢出、NaN 及尾掩码走什么路径？指令和周期减少是否由反汇编支持？

## 7. 验收标准

固定输入、设备与工具链，只切换本卡动作做基线对照；直接观测 `instruction_count, vector_instruction_count, kernel_duration`（对应瓶颈 `slow_instruction_throughput, instruction_overhead`）及端到端耗时，并验证尾块、边界 shape 与数值精度无回归。

该策略来自机制文档先验，来源于源库实际算子优化案例整理，迁移到新算子时须按正文边界复核；若直接指标未改善或任一正确性/精度项不通过，应回退基线。源库硬件分类不等于本卡已验证的平台。

## 检索卡（短卡）

动作：仅以目标支持的融合/折叠指令替换对应算术序列；先确认允许的舍入语义。
适用：目标 AscendC::MulAddDst 重载支持的 UB dtype、地址及掩码组合。
限制：融合前后的舍入、溢出、特殊值及尾掩码必须满足现有精度合同。
范围：逐元素向量表达式的指令选型及舍入边界。
检索词：vector_arithmetic_fused_instruction、instruction_substitution、slow_instruction_throughput、instruction_overhead、instruction_count、vector_instruction_count、kernel_duration。
机会：采集定位到 slow_instruction_throughput、instruction_overhead 位于关键路径，且可通过 instruction_count、vector_instruction_count、kernel_duration 直接验证改善。
代价：重载约束可能增加转换和临时值，计入指令数、寄存器及端到端耗时。
