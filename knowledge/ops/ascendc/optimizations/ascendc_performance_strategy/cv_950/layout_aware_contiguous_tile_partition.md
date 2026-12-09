---
type: Optimization
title: "按固定布局选择连续基本块切分轴"
description: "保持外部布局和归约合同，按真实 stride 对照合法的连续切分轴。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.programming_model.execution_unit.vector, topic.tiling, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/layout_aware_contiguous_tile_partition/strategy.md
  role: supporting
created_at: "2026-12-02T06:22:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：按固定布局选择连续基本块切分轴

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/layout_aware_contiguous_tile_partition.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

相同逻辑张量的不同维序会改变连续轴。固定切同一逻辑轴可能把连续基本块拆成跳地址片段；按实际 stride 选择切分轴，可在不转换输入布局的前提下提高有效事务占比。布局名称本身不够，还要检查真实 stride、转置和尾部。

与 [layout_transform_hoist_to_producer（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/layout_transform_hoist_to_producer/strategy.md) 改生产侧输出格式不同，本条保持外部布局不变；与 [strided_view_coarse_task](../vec_950/strided_view_coarse_task.md) 为保住大计算块而接受非连续视图不同，本条在合法粒度内优先保持搬运连续。基本块变小的代价须单独核算，不能假定连续性必然优于粗粒度。

## 2. 性能问题模式

全局搬运的有效带宽低，访问轨迹显示 tile 内多次跳地址、短事务或搬运描述符过多。历史案例的带宽差仅供定位；按目标地址追踪判断实际对齐与连续长度。记录相同有效数据的事务数、大小分布、搬运指令数、有效与实际字节比，并检查两侧消费者是否要求冲突的连续轴。

## 3. 正确性红线

- 显式定义新分块的逻辑坐标到物理偏移映射，更新所有内部生产者、消费者、mask、广播和尾部地址，保持外部维序不变。
- 转置标记、Cube 操作数布局及实际 stride 一致；维序变化不能改变数学转置含义。
- 输入输出接口布局不变；别名、原地更新、输出归属及工作区生命周期必须核对。对照只切换轴选择，应保持原归约组及归约协议。若必须拆组，更换归约协议需单独验证。
- 量化参数、随机 mask 和位置相关系数仍按逻辑坐标关联，不按重排后的线性地址误索引。

## 4. 泛化条件

适用范围以 M/N 可调分核和合法 ND→NZ 输入路径为例。按实际 stride 判断连续访问轴，保持逻辑坐标、输出归属与尾段。参见[A3 分块](../cv_a3/mn_multicore_partition.md)和[950 分块](mn_multicore_partition.md)和[布局和跨度合同](../../../apis/simd_api/basic_api/cube_compute_isasi/cube_compute_load/data_copy_gm_to_l1_nd2_nz.md)。

适用：跨步访问是已观测瓶颈，存在可保持语义与容量的连续切分轴。拒绝：所有合法切分都不连续；新分块破坏复用或让计算粒度低效；下游访问显著恶化；现有 tile 已连续。不同 shape 和消费者组合需分别评估；若必须改变外部布局，转入生产侧布局转换策略，不将两项变更混为一个实验。

## 5. 实施步骤

1. 画出生产到消费的访问轴和 stride，定位主要非连续路径。
2. 比较当前布局的合法切分轴，建立索引、归约所有权和尾部验证。
3. 更新内部数据流，仅改变切分选择，记录事务量、tile 数、复用和 workspace。
4. 同时测量目标 kernel 与必要收尾阶段，检查连续性收益是否被小块计算或新增归约代价抵消。

## 6. LLM 前置问题

输入真实 stride 是什么？哪个轴切分后保持连续？哪一侧会退化？归约所有权和计算粒度是否仍合法？全部必要阶段的字节量和耗时是否下降？

## 7. 验收标准

分块映射、尾部、广播、归约所有权和接口均正确；主路径事务效率提高，同口径目标计算 kernel 时间改善，且完整执行链仍改善。仅上游或 host 耗时下降不能作为目标 kernel 的主指标收益。若地址更连续却事务效率未变，则原瓶颈归因需重查；若新小块开销或下游退化抵消收益，拒绝该方案。

## 检索卡（短卡）

动作：按各操作数实际 stride 选择切分轴，保留外部布局。
适用：访问轨迹显示跳步与短事务拖慢关键搬运，且有合法切轴。
限制：同步更新生产消费索引、量化参数、随机掩码和尾块；保持原归约组。
范围：固定布局内的切分轴。
检索词：layout_aware_contiguous_tile_partition、stride、连续事务、切分轴。
机会：相同有效字节下减少短事务和描述符。
代价：小块可能降低 Cube 利用率或打散另一侧复用。
