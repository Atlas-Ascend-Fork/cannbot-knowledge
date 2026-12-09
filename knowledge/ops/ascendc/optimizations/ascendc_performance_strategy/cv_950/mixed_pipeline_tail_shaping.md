---
type: Optimization
title: "按计算单元配比选择稳态块形"
description: "在既有 Cube/Vector 配比与交接协议下比较稳态块形，核对对末轮拖尾的影响。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.programming_model.execution_unit.vector, topic.tiling, topic.implementation.synchronization]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/mixed_pipeline_tail_shaping/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：按计算单元配比选择稳态块形

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/mixed_pipeline_tail_shaping.md#L40)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅按计算单元配比选择合法块形；保持末轮拆分和边界方案。

本次只评估该主干预的直接作用；布局、容量、尾块、所有权与必需同步的联动是正确性义务，不另计独立收益。独立的其他独立优化不得默认同时启用，也不继承原组合的历史收益。

## 2. 性能问题模式

同一块形决定 Cube 与 Vector 的工作量，稳定的混合任务配比下，一侧在收尾持续等待另一侧。先从两侧时间线确认是单位工作比失衡，排除仅由不满核、动态长尾或批次发布慢导致的空闲。

## 3. 正确性红线

保持任务类型、核配比、槽所有权、末轮拆分规则及归约 K 协议。只在既有合法 M/N 输出块形中扫描，使输出归属无重漏。容量按实际并存产物、对齐和在途槽求峰值。最后一轮任务变少时必须沿用原空任务和事件回收合同。

## 4. 泛化条件

适用范围限于目标已有合法 MIX 核型和对应读写合同的路径。用实际参与的 AIC/AIV、块尺寸与消费者负载选择候选，保持末轮和尾块语义。参见[MIX 核型合同](../../../apis/simd_api/basic_api/kernel_tiling/set_kernel_type.md)和[A3 分块路径](../../../operators/aclnn/nn/matmul/fused_quant_matmul_weight_nz.md)和[950 分块路径](../../../operators/aclnn/nn/matmul/quant_matmul_950.md)。

## 5. 实施步骤

分离稳态和尾轮，按实际任务和所有权表调整尾轮块形或有效核分布。

## 6. LLM 前置问题

尾轮空泡来自工作不均还是同步？更换块形后谁负责最后发布与排空？

## 7. 验收标准

固定末轮处理策略，对照有效工作量、Cube/Vector 末次完成时间、流水尾空闲及 kernel 总时长，覆盖不整除尾、块少于核和单轮工作。若稳态减速超过尾部收益、协议不闭合或精度变化超合同，恢复原块形。

## 检索卡（短卡）

动作：在现有混合任务配比内扫描稳态输出块形。
适用：目标已有合法 MIX 核型和对应读写合同的路径。
限制：固定归约、核配比、末轮拆分方案与所有权。
范围：稳态 M/N 块形。
检索词：mixed_pipeline_tail_shaping、Cube、Vector、末轮拖尾。
机会：尾部一侧等待另一侧完成同批工作。
代价：新块形可能增加稳态发射或缓冲压力。
