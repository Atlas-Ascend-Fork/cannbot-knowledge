---
type: Optimization
title: "索引小数据批量落片以消除逐元素全局标量访存"
description: "仅批量搬入索引并片上访问；保持聚集方向和索引生成算法。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/index_staging_and_gather_direction/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：索引小数据批量落片以消除逐元素全局标量访存

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/index_staging_and_gather_direction.md#L40)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅批量搬入索引并片上访问；保持聚集方向和索引生成算法。

## 2. 性能问题模式

本策略对应的候选瓶颈模式：redundant_operand_load, mte2_bound。这些是来源覆盖的候选症状，不证明当前原因成立。先用当前采集产物定位对应的源码位置；若症状来自其他独立原因，按实际原因选择策略。

## 3. 正确性红线

- 索引数据必须由生产者写完成并正确同步后才可被读；批量搬运前须确认该前提，否则会读到未就绪数据。
- 片上缓冲容量须能容纳该批索引；超出时须分片，分片不得破坏索引与数据的对应关系。
- 聚集方向的选择只改访问组织方式，不得改变元素对应关系与输出顺序。
- 批量生成的索引须与逐元素方式逐项一致，包括边界与越界处理。

## 4. 泛化条件

- 索引由生产者发布后可成批合法搬入 UB，且同一批索引会被多次用到或逐项 GM 取数已成为等待。
- 索引无法放入可用 UB、索引一次使用且搬入代价更高，或批量路径会读取未发布索引时，保留原访问。

[A3 索引批量搬运](../fa_a3/contiguous_datacopy_coalescing.md)与 [950 索引批量搬运](index_scalar_bulk_mte2_ub_resident_lesson.md)用来核对搬入和片上消费的顺序。Gather 方向仍须按实际索引与数据布局选择。

## 5. 实施步骤

1. 绑定当前基线、采集和源码位置，确认实际原因与本策略核心动作对应。
2. 将本策略核心动作映射到目标代码/API：仅批量搬入索引并片上访问；保持聚集方向和索引生成算法。
3. 仅实现本条和保证正确性必需的联动，固定其他独立开关；保留原路径用于对照和回退。
4. 在边界 case 上验证覆盖、精度与生命周期，再采集直接观测量：transfer_bytes, transfer_count, kernel_duration；这些观测量需结合具体改法选择，不能只报总时。
5. 使用同一正式口径比较目标耗时与噪声，逐项记录实现偏差、未知项和回退；组合试验另立记录。

## 6. LLM 前置问题

索引何时完成发布？尾批搬多少有效项？如何分别比较索引流量与 Gather 本体耗时？

## 7. 验收标准

固定输入、设备与工具链，只切换本卡动作做基线对照；直接观测 `transfer_bytes, transfer_count, kernel_duration`（对应瓶颈 `redundant_operand_load, mte2_bound`）及端到端耗时，并验证尾块、边界 shape 与数值精度无回归。

该策略来自机制文档先验，来源于源库实际算子优化案例整理，迁移到新算子时须按正文边界复核；若直接指标未改善或任一正确性/精度项不通过，应回退基线。源库硬件分类不等于本卡已验证的平台。

## 检索卡（短卡）

动作：仅批量搬入索引并片上访问；保持聚集方向和索引生成算法。
适用：适用范围以先批量搬入连续索引、再在 UB 读索引或按目标 Gather 取值的路径为例。
限制：索引数据必须由生产者写完成并正确同步后才可被读；批量搬运前须确认该前提，否则会读到未就绪数据。
范围：Gather 前的索引表搬入、片上驻留与寻址。
检索词：index_staging_and_gather_direction、operand_onchip_residency、redundant_operand_load、mte2_bound、transfer_bytes、transfer_count、kernel_duration。
机会：采集定位到 redundant_operand_load、mte2_bound 位于关键路径，且可通过 transfer_bytes、transfer_count、kernel_duration 直接验证改善。
代价：片上缓冲容量须能容纳该批索引；超出时须分片，分片不得破坏索引与数据的对应关系。
