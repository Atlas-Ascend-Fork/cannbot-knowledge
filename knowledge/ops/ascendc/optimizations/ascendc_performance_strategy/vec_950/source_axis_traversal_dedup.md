---
type: Optimization
title: "按来源轴聚拢遍历以去除重复来源读取"
description: "仅改变来源与目的的遍历组织以复用来源数据；不同时跳过全掩蔽来源。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.precision, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/source_axis_traversal_dedup/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：按来源轴聚拢遍历以去除重复来源读取

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/source_axis_traversal_dedup.md#L49)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

多个目标索引反复读取同一来源、重复流量可在剖析中观测到时，按来源聚拢遍历并保留从来源到所有有效目标的映射。复用来源读取及各目标共同的量化前中间值。

本条只调整遍历组织，跳过全掩蔽来源可另行对照。

## 2. 性能问题模式

本策略对应的候选瓶颈模式：redundant_operand_load, l2_thrash。这些是来源覆盖的候选症状，不证明当前原因成立。先用当前采集产物定位对应的源码位置；若症状来自其他独立原因，按实际原因选择策略。

## 3. 正确性红线

- 哨兵和越界索引不写回，每个有效目的单元必须完整覆盖。若有重复目的地址、顺序依赖或归约，先证明原有写入与累加顺序得到保留。
- 输出按行或分组量化时，对每个输出使用自己的 scale、零点、舍入及饱和规则。只有这些合同和输入值都相同时，才可复用最终量化结果。
- 索引缓冲的读取路径随遍历方式同步调整，依赖原遍历次数的附属统计须保持原语义。

## 4. 泛化条件

- 多个有效目标共享同一来源，按来源成组能复用读取及共用的量化前值，目标仍可按原映射写回。
- 重排会改变重复目标的写入或归约顺序时保留原遍历。各输出量化参数不同，只复用共用的量化前值。

## 5. 实施步骤

1. 绑定当前基线、采集和源码位置，确认实际原因与本策略核心动作对应。
2. 将本策略核心动作映射到目标代码/API：仅改变来源与目的的遍历组织以复用来源数据；不同时跳过全掩蔽来源。
3. 仅实现本条和保证正确性必需的联动，固定其他独立开关；保留原路径用于对照和回退。
4. 在边界 case 上验证覆盖、精度与生命周期，再采集直接观测量：transfer_bytes, l2_hit_rate, kernel_duration；这些观测量需结合具体改法选择，不能只报总时。
5. 使用同一正式口径比较目标耗时与噪声，逐项记录实现偏差、未知项和回退；组合试验另立记录。

## 6. LLM 前置问题

哪个来源对应哪些有效目标？哨兵与重复目的地址怎么处理？各目的 scale、零点和舍入是否分别应用，读侧节省能否覆盖离散写？

## 7. 验收标准

覆盖一个来源对应多个目标的情况。若共同输入为 4，两行 scale 分别为 1、2，零点为 0，按 round(x/scale) 的结果应分别为 4 和 2。另验哨兵、空范围、重复目的地址和边界形状。与原路径对照精度、全局读流量和端到端耗时。

这些验证须在目标设备和 SDK 上完成。证据缺失、正确性不通过或端到端无收益时，保留原路径。

## 检索卡（短卡）

动作：仅改变来源与目的的遍历组织以复用来源数据；不同时跳过全掩蔽来源。
适用：多个有效目标共享同一来源，按来源成组能复用读取及共用的量化前值，目标仍可按原映射写回。
限制：只对有效输出索引写出；哨兵（无效索引）必须跳过。
范围：按来源索引遍历的读取顺序、驻留与输出归属。
检索词：source_axis_traversal_dedup、traversal_order_optimization、redundant_operand_load、l2_thrash、transfer_bytes、l2_hit_rate、kernel_duration。
机会：采集定位到 redundant_operand_load、l2_thrash 位于关键路径，且可通过 transfer_bytes、l2_hit_rate、kernel_duration 直接验证改善。
代价：按来源聚拢可能让输出写入离散并增加片上暂存；读侧节省不覆盖写侧代价时回退。
