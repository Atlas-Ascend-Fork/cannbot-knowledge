---
type: Optimization
title: "把对同一地址的重复读聚簇，让冷缺失摊薄为热命中"
description: "同址数据被多路消费且缓存能在复用间隔内保留时，将合法读取安排在相邻时段，按目标命中率和端到端耗时验证。"
tags: [task.optimization, topic.implementation.pipeline, topic.implementation.synchronization, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/repeated_read_l2_reuse_clustering/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：把对同一地址的重复读聚簇，让冷缺失摊薄为热命中

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/repeated_read_l2_reuse_clustering.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

多路消费者重复读取同一份已就绪的数据时，缩短访问间隔可以提高时间局部性。后续读取能否命中取决于目标缓存层级、地址映射、工作集和其他请求的竞争。按消费者打散或按同址聚拢都需要以目标计数和时间线对照。

源案例的冷读与近三倍时延是特定配置的对照结果。复用倍数为一、工作集超过有效容量或依赖限制重排时，沿用原分派。

## 2. 性能问题模式

- 单次访问耗时呈双峰（长短相间）。
- 对照同址读的间隔、L2 缺失和实际下一级流量，区分容量淘汰与可复用读。
- 平均单次耗时随复用倍数增大而下降。
- 缓存命中率随复用倍数与批大小非线性变化。

## 3. 正确性红线

- 聚簇只改变调度顺序，不得改变各消费者的数据依赖与同步。
- 跨核复用时禁止把"同址"当成"同数据可见"，须保证写入已完成。
- 分派顺序变更后须复查越界与顺序敏感语义。

## 4. 泛化条件

可在目标支持的 L2 宏块和蛇形遍历场景测试同址复用。按真实工作集、地址间隔以及 L2 与下一级流量计数证明收益。参见[A3 宏块复用路径](../../../operators/aclnn/transformer/mc2/matmul_allto_all.md)和[950 宏块遍历路径](../../../operators/direct/transformer/gmm/grouped_matmul_950.md)。

适用：同一操作数被多路消费的搬运与计算。

matmul 家族的迁移路径：分组矩阵乘中同一 token 隐状态被多个专家权重读取、同一专家权重被多 token 复用、权重聚集阶段的重复读。

不适用：无重复读、工作集远超有效缓存或访问依赖要求强顺序。小数据高频搬运若由启动固定项和复杂流水主导，即便缓存命中也慢，应优先一次搬入常驻或合并；小数据界限按目标固定延迟与实际搬运曲线确定。

分流：与 [multicore_k_access_stagger（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/multicore_k_access_stagger/strategy.md) 方向相反（那条错峰以降并发冲突，本条提高同址重复读的时间局部性）；与 [l2_serpentine_macro_tile_traversal（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/l2_serpentine_macro_tile_traversal/strategy.md)、[l2_live_working_set_partition](l2_live_working_set_partition.md) 为邻近复用机制；[按来源轴聚拢遍历](../vec_950/source_axis_traversal_dedup.md)复用同源值和可共享的量化前中间量。与 [multicore_k_access_stagger（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/multicore_k_access_stagger/strategy.md) 的分流条件写为「复用容量前提与命中率」：复用容量够且命中率高时聚簇收益成立，否则先补容量或提高复用倍数；两条须互指（来源 §十七之二）。

## 5. 实施步骤

1. 统计同址重复读次数与冷缺失次数。
2. 量化当前间隔和缓存命中，判断有多少读取可复用。
3. 调整分派与循环顺序，使同一地址的多次读落在同核相邻位置。
4. 工作集超容量时先做分块或提高复用倍数摊薄。
5. 对照确认平均单次读耗时下降。

## 6. LLM 前置问题

同一地址被读几次、由哪些消费者？当前分派顺序是否已聚簇？共享缓存容量与工作集之比？场景是小批量还是稳态？

## 7. 验收标准

输出、依赖和可见性与基线一致；对照实际缺失、读流量、平均读耗时和端到端耗时。

## 检索卡（短卡）

动作：把对同一地址的重复读聚簇，让冷缺失摊薄为热命中。
适用：同一操作数被多路消费的搬运与计算。
限制：聚簇只改变调度顺序，不得改变各消费者的数据依赖与同步。
范围：多核任务的 GM 重复读取顺序与 L2 工作集复用。
检索词：repeated_read_l2_reuse_clustering、traversal_order_optimization、l2_thrash、latency_distribution、l2_hit_rate。
机会：单次访问耗时呈双峰（长短相间）。
代价：聚簇可能压缩并行度或改变输出访问顺序；复用距离仍超出有效工作集时，重排开销无法摊薄。
