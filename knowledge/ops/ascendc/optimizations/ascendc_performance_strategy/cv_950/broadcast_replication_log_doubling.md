---
type: Optimization
title: "用倍增复制把小操作数展开到大份数，复制指令数由线性降为对数"
description: "必须物化多份片上副本时，用已写完的连续前缀倍增复制，逐段核对指令限制和总耗时。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/broadcast_replication_log_doubling/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：用倍增复制把小操作数展开到大份数，复制指令数由线性降为对数

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/broadcast_replication_log_doubling.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

把一行或一块数据沿某轴展开成多份时，常见实现是循环复制或直接展开成同阶条数的指令。代价是指令条数与份数成正比，份数大时复制本身成为向量段的主要开销，展开还让生成代码随份数膨胀。改造是先复制一份得到两份，再由两份复制得到四份，依此类推，最后一步用余量补齐；当单次复制可以覆盖完整连续前缀时，逻辑复制步骤从线性降为对数。实际指令可能因长度、对齐或 repeat 上限拆分，写字节量仍随份数增长。

反事实：不做倍增时，复制与展开指令数随份数线性增长，份数大时复制阶段压过真正的计算；动态场景下展开份数不可预测，编译产物与份数强相关。

边界：份数很小时倍增无优势（步数相当甚至多一步分支）；需要一份可写的目标缓冲放得下全部展开结果；非二的幂的余量分支要处理正确；源与目标若在同一缓冲需保证不自我覆盖；能用"重复步长置零"让指令在重复之间复用同一份数据时，根本不需要物理展开，应优先那条路。

## 2. 性能问题模式

- 向量段指令数或生成代码体积随展开份数线性增长，而有效计算量不变。
- 复制类指令占比高、单条都很短；份数增大一个量级时耗时同比例增长。
- 动态场景下编译产物与展开份数强相关。

## 3. 正确性红线

- 倍增链后目标区间必须被完整覆盖且不越界；余量部分与幂次部分不得重叠。
- 初始化一份后，每步将已完成的前缀复制到紧邻的非重叠区间，长度为已写份数与剩余份数的较小值。下一步读取前须确认上一步已写完；跨流水使用合法同步。
- 展开结果与逐份复制必须逐元素等价（含尾部不对齐元素）。

## 4. 泛化条件

适用范围限于按产品重载合法对齐的 UB→UB 连续复制。每步从已完成的前缀复制到互不重叠的目标后缀，最后一段按真实余量处理。参见[连续 UB 复制合同](../../../apis/simd_api/basic_api/memory_vector_compute/data_move/data_copy_ub_to_ub_continuous.md)。

适用：任何"源数据已在片上、需要沿某轴物理展开成多份"的场景。

matmul 家族的迁移路径：向量尾段把逐通道或逐 token 的缩放与偏置沿另一维物理展开时的复制阶段（把一行缩放展开成多行、把一列偏置展开成多列）。

不适用：能合法直接复用一份输入，无须物化；或份数不足以抵消同步和控制开销。

分流：与 [serial_recurrence_log_depth_doubling（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/serial_recurrence_log_depth_doubling/strategy.md) 是同一"倍增把线性降为对数"的技巧但对象不同（那条针对串行递推的依赖深度，本条针对数据复制的指令条数），两条须互指；[vector_instruction_fill_and_fold（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/vector_instruction_fill_and_fold/strategy.md) 讲把指令打满，不涉及复制次数。

## 5. 实施步骤

1. 统计当前展开份数与复制、展开指令条数，确认复制开销占比。
2. 在片上准备可容纳全部展开结果的目标缓冲。
3. 用倍增链逐步复制，步数上限按份数的对数设置。
4. 末尾单独补齐余量并带正确偏移。
5. 校验展开结果与逐份复制逐元素一致。
6. 份数低于阈值时回退简单复制。

## 6. LLM 前置问题

展开份数有多大？当前复制指令数与份数是否成正比？目标缓冲能否容纳全部展开结果、源与目标是否重叠？份数是否常为二的幂、余量分支代价是否可接受？能否用重复步长置零直接复用？

## 7. 验收标准

覆盖 0、1、非二次幂、最大支持份数及对齐尾部，验证所有有效字节一致。比较实际指令数、复制耗时和全段耗时；缓冲放不下或收益不稳定时恢复逐份复制。

## 检索卡（短卡）

动作：将已写完的连续前缀复制到后方空区间，最后一步按剩余份数裁剪。
适用：按产品重载合法对齐的 UB→UB 连续复制。
限制：无读写重叠，核对有效字节、指令长度、对齐和每轮可见性。
范围：片上原样复制，不改变广播数学语义。
检索词：broadcast_replication_log_doubling、倍增复制、广播物化、复制指令。
机会：逐份复制的发射成本占向量段较高。
代价：展开总写入量仍随份数增加，还可能引入轮间依赖。
