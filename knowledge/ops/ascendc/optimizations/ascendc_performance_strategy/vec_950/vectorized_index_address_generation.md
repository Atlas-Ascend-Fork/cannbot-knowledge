---
type: Optimization
title: "向量化批量生成索引与物理地址"
description: "仅用受支持的向量路径替代逐元素标量索引/地址计算；保持搬运方向和物理语义。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.precision, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/vectorized_index_address_generation/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：向量化批量生成索引与物理地址

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/index_staging_and_gather_direction.md#L42)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅用受支持的向量路径替代逐元素标量索引/地址计算；保持搬运方向和物理语义。

## 2. 性能问题模式

本策略对应的候选瓶颈模式：scalar_overhead。这些是来源覆盖的候选症状，不证明当前原因成立。先用当前采集产物定位对应的源码位置；若症状来自其他独立原因，按实际原因选择策略。

## 3. 正确性红线

- 索引数据必须由生产者写完成并正确同步后才可被读；批量搬运前须确认该前提，否则会读到未就绪数据。
- 片上缓冲容量须能容纳该批索引；超出时须分片，分片不得破坏索引与数据的对应关系。
- 聚集方向的选择只改访问组织方式，不得改变元素对应关系与输出顺序。
- 批量生成的索引须与逐元素方式逐项一致，包括边界与越界处理。

## 4. 泛化条件

- 地址可表成目标支持的整数向量映射，基线反复逐元素生成相同模式的索引或地址。
- 映射含跨 lane 状态、溢出风险、硬件不支持的整数宽度或无法掩蔽的越界地址时，保留标量路径。

[A3 向量索引生成](../../../operators/aclnn/nn/index/expand_into_jagged_permute.md)和 [950 向量索引生成](../../../operators/direct/transformer/moe/moe_re_routing_950.md)提供不同实现例证。各按目标重载和有效坐标核对整数位宽、地址步进与尾块。

## 5. 实施步骤

1. 绑定当前基线、采集和源码位置，确认实际原因与本策略核心动作对应。
2. 将本策略核心动作映射到目标代码/API：仅用受支持的向量路径替代逐元素标量索引/地址计算；保持搬运方向和物理语义。
3. 仅实现本条和保证正确性必需的联动，固定其他独立开关；保留原路径用于对照和回退。
4. 在边界 case 上验证覆盖、精度与生命周期，再采集直接观测量：scalar_instruction_share, instruction_count, kernel_duration；这些观测量需结合具体改法选择，不能只报总时。
5. 使用同一正式口径比较目标耗时与噪声，逐项记录实现偏差、未知项和回退；组合试验另立记录。

## 6. LLM 前置问题

坐标到偏移的乘加在哪种位宽下精确？合法最大坐标与尾 lane 如何测试？索引向量化后 Gather 或搬运方向是否保持？

## 7. 验收标准

固定输入、设备与工具链，只切换本卡动作做基线对照；直接观测 `scalar_instruction_share, instruction_count, kernel_duration`（对应瓶颈 `scalar_overhead`）及端到端耗时，并验证尾块、边界 shape 与数值精度无回归。

该策略来自机制文档先验，来源于源库实际算子优化案例整理，迁移到新算子时须按正文边界复核；若直接指标未改善或任一正确性/精度项不通过，应回退基线。源库硬件分类不等于本卡已验证的平台。

## 检索卡（短卡）

动作：仅用受支持的向量路径替代逐元素标量索引/地址计算；保持搬运方向和物理语义。
适用：目标向量重载支持的合法整数仿射索引，按有效坐标核对位宽、地址步进和尾有效区。
限制：按目标整数位宽证明地址计算无溢出，为越界或无效尾 lane 保留屏蔽。
范围：向量索引、坐标变换与物理地址批量生成。
检索词：vectorized_index_address_generation、index_generation_optimization、scalar_overhead、scalar_instruction_share、instruction_count、kernel_duration。
机会：采集定位到 scalar_overhead 位于关键路径，且可通过 scalar_instruction_share、instruction_count、kernel_duration 直接验证改善。
代价：向量批量索引占寄存器或片上空间，计入转换、掩码与 Gather 代价。
