---
type: Optimization
title: "独立批输入攒批搬入以摊薄传输启动"
description: "对合法相邻批输入做合并搬入，保持逐批计算和原输出节奏。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.programming_model.execution_unit.vector, topic.tiling, topic.implementation.synchronization]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/hierarchical_batch_transfer_amortization/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：独立批输入攒批搬入以摊薄传输启动

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/hierarchical_batch_transfer_amortization.md#L31)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅增加输入装载批数与必要驻留；计算逐批执行，输出攒批方式保持对照一致。

本次只评估该主干预的直接作用；布局、容量、尾块、所有权与必需同步的联动是正确性义务，不另计独立收益。独立的其他独立优化不得默认同时启用，也不继承原组合的历史收益。

## 2. 性能问题模式

独立批的输入按批重复发起小搬运，关键路径受请求启动影响；目标接口支持这些批次的连续或可表示 stride。只增加输入装载批数，不改变计算顺序、分核和输出攒批方式。

## 3. 正确性红线

核对各输入、Bias 和量化参数的批索引与字节步长。广播只复用映射相同的参数，非整除尾批按实际有效数搬入，不能扩大源地址范围。分开记录输入槽、级间操作数槽和结果槽的发布至最后读者间隔，按对齐实际大小求峰值；结果槽保持原协议。

## 4. 泛化条件

适用范围限于受支持的 GM→L1 ND→NZ 多矩阵搬运路径。逐项核对 ndNum、跨矩阵间距、合法尾块及片上峰值，原输出消费协议沿用基线。参见[批量 ND→NZ 搬运](../../../apis/simd_api/basic_api/cube_compute_isasi/cube_compute_load/data_copy_gm_to_l1_nd2_nz.md)。

## 5. 实施步骤

把可合法合并的相邻搬运按内层连续段和外层批次分组，重新核算步距和峰值缓冲。

## 6. LLM 前置问题

批次是否真正连续？合批后尾部覆盖和队列积压是否仍合法？

## 7. 验收标准

固定每批计算与输出搬出，对照合法输入攒批档位。测输入请求数、有效突发、等待、峰值空间及总时长；检查单批、短尾、不同 stride 和广播。无法保持索引/生命周期或测不到稳定收益时回退原输入粒度。

## 检索卡（短卡）

动作：合并合法相邻批的输入搬入，仍按原方式逐批计算和写回。
适用：受支持的 GM→L1 ND→NZ 多矩阵搬运路径。
限制：尾批、参数广播和各级槽生命周期均按实际批数。
范围：输入装载粒度。
检索词：hierarchical_batch_transfer_amortization、独立批、输入攒批、MTE2、burst_length。
机会：输入重复短请求占用明显。
代价：输入驻留时间和峰值片上容量上升。
