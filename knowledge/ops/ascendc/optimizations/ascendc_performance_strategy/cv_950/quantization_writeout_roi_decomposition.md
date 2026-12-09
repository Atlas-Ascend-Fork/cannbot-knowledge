---
type: Optimization
title: "量化版反而更慢时按搬出路径分解定收益上限，不划算即回退精度档"
description: "分开测量化路径的中间搬出、转换、计算和净耗时，按合法精度选择方案。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.tiling, topic.implementation.synchronization]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/quantization_writeout_roi_decomposition/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：量化版反而更慢时按搬出路径分解定收益上限，不划算即回退精度档

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/quantization_writeout_roi_decomposition.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

对账量化路径的实际中间/最终写出、转换和计算。

## 2. 性能问题模式

低位宽路径压缩了部分输入，未必降低输出与中间流量。分别记录片上直达、落 GM 再读、最终输出与重算路径的实际字节、时间及计算。若每 K 段产生相同大小的部分和，其字节可估为段数乘单段有效字节；更大块是否真降低总流量还取决于写出路径、填充和复用。

## 3. 正确性红线

比较同一任务与可接受的精度合同，显式列出不同输入/输出类型以及必要转换；有契约授权才能改变精度档。保留完整量化统计域与参数映射，分块不能改变所用系数。不溢出需按目标范围与合同验证，钳位、混合精度等是独立数值改动。整块驻留只是一个候选；有合规两遍分块等替代时分别测量。

## 4. 泛化条件

量化后速度低于预期且中间写出可测。

## 5. 实施步骤

固定精度方案先扫合法块形；分记直达、落 GM 再读和最终写回，再分别比较其他合法精度方案。

## 6. LLM 前置问题

节省的是输入、部分和还是输出流量？块形变化和量化变化是否分别测过？

## 7. 验收标准

分阶段记录实际 GM 与片上流量、向量转换、Cube、同步和端到端时间。固定量化方案扫合法块形，再单独比较不同合法精度路径；用尾 K、不同参数组、大动态范围和非有限值检验。未通过精度或回写节省不能抵消代价时保留原派发。

## 检索卡（短卡）

动作：对账量化路径的实际中间/最终写出、转换和计算。
适用：量化后速度低于预期且中间写出可测。
限制：写出模型须基于真实段数和字节；保持量化域和精度合同。
范围：量化搬出收益诊断和路径选择。
检索词：quantization_writeout_roi_decomposition、量化、搬出、部分和、GM 中转。
机会：定位中间往返是否抵消输入压缩。
代价：额外转换、存活空间或多段计算可能超过节省。
