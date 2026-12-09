---
type: Optimization
title: "按实测代价选择连续读或连续写的聚集方向"
description: "对照源连续和目标连续两种访问组织，保持相同的动态索引语义。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/gather_direction_cost_selection/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：按实测代价选择连续读或连续写的聚集方向

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/index_staging_and_gather_direction.md#L41)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅切换聚集方向；保持索引表示、生成方式和驻留策略。

本次只评估该主干预的直接作用；布局、容量、尾块、所有权与必需同步的联动是正确性义务，不另计独立收益。独立的其他独立优化不得默认同时启用，也不继承原组合的历史收益。

## 2. 性能问题模式

动态索引不可由静态偏移消除，且读写连续性明显不对称。以相同索引、缓存和工作量比较「按输出顺序做离散读」和「按源顺序做离散写」。只有能在当前表示和预算下证明输出地址映射及冲突协议，才评估后者。

## 3. 正确性红线

索引生产完成再读，按目标接口核对单位、范围与边界策略。验证每一对输入和输出坐标对应不变。重复源索引可对应不同输出，不能误用只支持双射的反向映射；目标写重叠时须保留原顺序与确定性，无法证明则保留原组织。计入索引、数据和临时槽的对齐峰值，保持真实尾长和发布/回收顺序。

## 4. 泛化条件

适用范围限于目标重载能表达索引和数据布局的 Gather/Scatter 候选。覆盖越界、尾掩码与重复写地址，再对照读写两侧成本。参见[Gather 接口](../../../apis/simd_api/basic_api/memory_vector_compute/scatter_gather/gather.md)和[Scatter 接口](../../../apis/simd_api/basic_api/memory_vector_compute/scatter_gather/scatter_isasi.md)。

## 5. 实施步骤

固定索引、有效性和输出归属，分别构建两种访问方向的合法地址映射。

## 6. LLM 前置问题

读连续和写连续分别省掉哪些事务？重复索引和尾块的处理是否仍等价？

## 7. 验收标准

固定索引生成和驻留以及其他优化，仅切换访问组织。测读、写事务和有效带宽及总耗时，覆盖重复索引、边界和尾批。若反向组织需要新索引结构或额外排序，则另行衡量；未稳定加速或改变输出时回退。

## 检索卡（短卡）

动作：对照目标连续的离散读和源连续的离散写。
适用：目标重载能表达索引和数据布局的 Gather/Scatter 候选。
限制：相同映射与输出顺序；重复索引不能当置换，核对范围和写冲突。
范围：动态索引数据流的访问方向。
检索词：gather_direction_cost_selection、Gather、Scatter、连续读、连续写。
机会：同一映射在另一方向的事务数更少。
代价：写离散或多重映射可增加事务和索引开销。
