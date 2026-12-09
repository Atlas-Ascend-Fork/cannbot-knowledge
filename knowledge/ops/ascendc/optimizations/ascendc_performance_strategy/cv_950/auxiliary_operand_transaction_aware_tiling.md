---
type: Optimization
title: "把量化辅助操作数的事务利用率纳入主矩阵分块选择"
description: "把 Scale、Offset 等辅助张量的事务填充率和供数等待计入矩阵分块成本，对照辅助面板合并搬运的净收益。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.tiling, topic.precision, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/auxiliary_operand_transaction_aware_tiling/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：把量化辅助操作数的事务利用率纳入主矩阵分块选择

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/auxiliary_operand_transaction_aware_tiling.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

主矩阵按计算峰值选出的块，不一定使 Scale、Offset 等小辅助张量有效传输。分组量化或转置布局下，辅助张量内轴过短会产生大量低填充事务与在途请求，反而阻塞矩阵供数。将辅助参数的加载次数、事务填充和队列占用加入同一个分块成本模型，必要时让相关归约面板全载或合并加载，牺牲部分主矩阵理想块形来降低整体供数成本。与 [quant_param_granularity_block_matching（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/quant_param_granularity_block_matching/strategy.md) 的语义粒度一致性不同，本条在语义已正确时优化物理事务效率。

## 2. 性能问题模式

权重输入字节不大但供数等待高；Scale/Offset 的碎片载入次数多、事务填充低，按主矩阵计算量调块无法解释性能。需分开计量主数据与辅助参数。

## 3. 正确性红线

- 每组 Scale/Offset 覆盖范围与权重索引一致，不能把 per-group 当 per-channel 复用。
- 面板全载或合并后，辅助参数容量、填充、地址和生命周期一起更新。
- 满足目标传输与队列限制，不能为了合并请求覆盖尚在使用的缓冲。
- 主矩阵分块改变后重新推导所有依赖参数，防止仅修改步长导致错档。

## 4. 泛化条件

适用范围以 E8M0 scale 的量化 MatMul 为例。按目标对齐、MTE2 搬运粒度、Scale 窗口与 L1 容量共同选择块形。原量化组和尾段寻址保持一致。参见[MX Scale 分块实现](../../../operators/aclnn/nn/matmul/transpose_quant_batch_mat_mul_weight_nz_950.md)。

通用的多操作数事务成本建模，具体事务粒度、在途能力与缓存策略依目标设备和 SDK。适合小辅助操作数拖慢供数的量化管线；若辅助参数已驻留或不在关键路径，则不强制全载。源码形状阈值和步长上限仅为案例，不能推广。

## 5. 实施步骤

1. 分开统计权重、Scale、Offset 的实际传输次数、有效字节和等待。
2. 联合枚举主块与辅助参数面板覆盖范围。
3. 计算全部缓冲、事务和队列预算，保留合法候选。
4. 对比默认计算优先块与辅助事务友好块的全链路时间。

## 6. LLM 前置问题

辅助参数实际访问内轴多长？每个事务有效字节多少？全载能减少哪些请求？额外容量占用是否挤掉主数据流水？

## 7. 验收标准

固定输入和计时区间，分别对照仅换主块及合法的辅助面板调整。检查跨量化组和尾 K 索引，记录有效字节、事务填充率、MTE2 等待、主矩阵吞吐和 kernel 耗时；只在精度与容量均合格且总耗时稳定改善时保留。否则恢复默认主块及辅助加载范围。

## 检索卡（短卡）

动作：用 Scale、Offset 的事务填充和供数等待筛选主矩阵块及对应辅助面板范围。
适用：分组量化或转置布局中的索引已正确，碎片化辅助读确实阻塞关键路径。
限制：保持量化分组索引、尾组有效范围、缓冲生命周期与队列上限。
范围：合法块形之间的物理供数成本比较。
检索词：auxiliary_operand_transaction_aware_tiling、Scale、Offset、分组量化、辅助面板、transaction_fill_ratio、mte2_stall_time。
机会：低填充小请求多，放大连续辅助载荷可能降低 MTE2 等待。
代价：更宽面板占用片上空间，可能挤掉主数据流水或降低 Cube 利用率。
