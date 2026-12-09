---
type: Optimization
title: "分组归约轴展平与必要块对角权重映射"
description: "将独立小分组重表达成块对角 GEMM，计入权重打包与跨组零区成本。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.implementation.synchronization, topic.precision, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/group_flatten_block_diagonal_weight_pack/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：分组归约轴展平与必要块对角权重映射

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/group_flatten_block_diagonal_weight_pack.md#L58)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅实现 group-flatten 的等价矩阵映射及必要块对角打包；不同时增加跨调用缓存。

本次只评估该主干预的直接作用；布局、容量、尾块、所有权与必需同步的联动是正确性义务，不另计独立收益。独立的其他独立优化不得默认同时启用，也不继承原组合的历史收益。

## 2. 性能问题模式

独立小分组 GEMM 或分组卷积的启动、对齐填充和小块执行浪费明显。先按真实组分别建立 K/N 段映射，比较合并后的零区算量与原开销。若目标无法以可接受成本处理零区，保留原分组。

## 3. 正确性红线

权重块对角映射只允许匹配组的 K 段贡献，各段真实边界、权重打包、pitch 和输出通道顺序须一致。稠密执行跨组零权重仍可能将 Inf/NaN 扩散；须证明非匹配组不会参与算术，或输入域及目标数值合同明确允许该实现。量化场景按实际零点编码逻辑零。Bias 对每个输出只加一次，保持原激活和累加合同。核对组尾、空组、对齐填充、临时空间峰值与发布回收。

## 4. 泛化条件

分组完全独立，单组小且启动或填充开销高。

## 5. 实施步骤

推导组轴展平后的块对角权重坐标和输出恢复规则，核算填零后的计算与搬运体量。

## 6. LLM 前置问题

块外零乘是否满足原特殊值合同？复用次数能否摊薄打包成本？

## 7. 验收标准

固定跨调用缓存策略，测同口径 packing 时间、零区实际乘加、任务次数及总时长。覆盖不均匀组、尾 K/N、特殊值合同和有无 Bias。输出映射、精度、容量或性能失败时恢复分组路径。

## 检索卡（短卡）

动作：按独立分组映射打包块对角权重，合并小任务执行。
适用：分组完全独立，单组小且启动或填充开销高。
限制：核对逻辑零和特殊值、分组边界、Bias 与输出通道。
范围：分组矩阵重表达，不增加缓存。
检索词：group_flatten_block_diagonal_weight_pack、分组 GEMM、块对角、零点。
机会：减少小任务发射和原对齐填充。
代价：增加打包、跨组零区乘加与峰值空间。
