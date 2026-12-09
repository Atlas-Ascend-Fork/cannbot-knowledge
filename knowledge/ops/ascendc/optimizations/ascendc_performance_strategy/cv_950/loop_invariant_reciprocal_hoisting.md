---
type: Optimization
title: "循环不变分母的倒数外提复用"
description: "仅外提已有倒数运算，证明分母和数值模式在外提范围内稳定。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/loop_invariant_reciprocal_hoisting/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：循环不变分母的倒数外提复用

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/division_replaced_by_reciprocal_mul.md#L50)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 已有合法倒数路径时，仅把不变分母的倒数计算移出循环；保持其他数值路径。

本次只评估该主干预的直接作用；布局、容量、尾块、所有权与必需同步的联动是正确性义务，不另计独立收益。独立的其他独立优化不得默认同时启用，也不继承原组合的历史收益。

## 2. 性能问题模式

循环已用相同数值模式求倒数；同一有效分母在多轮重复求逆且这项开销尚未被编译器消除。按反汇编或目标采集确认，不依赖源码中求逆语句次数推断。

## 3. 正确性红线

证明整个外提范围内，分母字节、dtype、近似模式和掩码执行域不变。别名、跨轮异步更新或分组切换时不能共享；可按已证不变的组外提。空循环或原分支未执行时不得提前求逆，保留零、次正规数、NaN/Inf 和异常语义。外提结果保持原存储精度，核对寄存器或片上缓冲生命周期。

## 4. 泛化条件

适用范围限于目标 Reciprocal 重载支持且基线已具备等价倒数路径的 half 或 float 分支。证明分母在复用域内不变，逐项保留非有限值和零分母合同。参见[倒数接口](../../../apis/simd_api/basic_api/memory_vector_compute/basic_arithmetic/reciprocal.md)。

## 5. 实施步骤

证明分母和精度模式跨目标循环不变后外提倒数；原路径保留给不满足准入的输入。

## 6. LLM 前置问题

循环内有哪些分支会改变分母？外提是否扩大了倒数的有效期和寄存器占用？

## 7. 验收标准

固定除法/倒数路径及舍入，只改变求逆时点。覆盖空轮、零极小值、分组尾和边界掩码，检查实际倒数次数、寄存器溢出、指令数和端到端耗时。任何合法性证据缺失或性能不稳则恢复循环内求逆。

## 检索卡（短卡）

动作：将已有的同一倒数运算移到已证明不变的范围外。
适用：目标 Reciprocal 重载支持且基线已具备等价倒数路径的 half 或 float 分支。
限制：保留空/条件执行、特殊值及原存储精度和生命周期。
范围：倒数求值位置，固定除法实现。
检索词：loop_invariant_reciprocal_hoisting、分母不变、倒数外提、掩码。
机会：可减少真实重复求逆。
代价：延长倒数存活，可能增加寄存器压力。
