---
type: Optimization
title: "消除中间缓冲的展开维度，把迭代轴交给地址偏移承接"
description: "只保留同时存活的中间计算面，并用合法偏移覆盖原迭代轴。"
tags: [task.optimization, topic.implementation.pipeline, topic.implementation.synchronization]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/intermediate_buffer_dimension_elision/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：消除中间缓冲的展开维度，把迭代轴交给地址偏移承接

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/intermediate_buffer_dimension_elision.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

展开类计算（把核尺寸或窗口轴展开成显式维度）常把展开结果的中间缓冲按"输出维度 × 核尺寸倍数"分配：缓冲维度里既有输出维度，也有被展开的核尺寸轴。缓冲尺寸因此比输出大出倍数级，随之而来的是分配失败风险与内存足迹膨胀——同一个算子在网络里跑（多算子并发、内存紧张）比单独跑慢一截，很多时候就是工作区分配与复用被挤压。

改造有两条互补：其一是把被展开的迭代轴移出缓冲维度，缓冲只保留"每轮计算于其上"的那些轴，被移出的轴组合由全局地址偏移承接——循环推进时地址按偏移前移，数据本身不落在缓冲里；其二是选择"每轮计算面"落在哪些轴上（计算面轴选择），让留在缓冲里的轴恰好是当轮要整体读写的那几维。

收益是数量级的：缓冲维度消掉被展开轴与分形轴的乘积后，工作区缩小数倍，分配失败消失，网络内与单算子耗时的差距随之收窄。代价是地址计算变复杂（偏移要覆盖全部被消掉的轴组合），且多核、多缓冲场景下要确保被复用的缓冲区间不冲突。

## 2. 性能问题模式

- 工作区尺寸与展开倍数同阶增长，出现分配失败或明显浪费。
- 同一算子网络内耗时约为单算子直跑的倍数。
- 缓冲维度数量多于实际每轮计算需要的轴数。
- 维度消除后工作区按数量级收缩、耗时恢复。

## 3. 正确性红线

- 地址偏移必须覆盖全部被消掉的轴组合，任何组合下读到的都是正确元素。
- 多核与多块缓冲不得复用冲突：同一块缓冲在被不同核复用时须有同步或分区保证。
- 列出跨迭代最后读者及异步完成点，证明释放后才能覆盖。若改变循环顺序，仍须保持依赖、累加次序合同和逻辑写回。
- 边界与尾块在被消维度上的处理须与展开实现一致。

## 4. 泛化条件

适用：中间缓冲含被展开的迭代轴、且该轴可由地址偏移承接（数据不要求同时驻留）。

不适用：被展开轴的数据必须整体驻留才能参与后续计算；或缓冲尺寸本就不构成压力。

边界：与 [bounded_inflight_handoff_slots（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/bounded_inflight_handoff_slots/strategy.md) 的分流——那条按在途预算给交接缓冲限槽数（预算上限）；本条直接消除缓冲维度（数量级收缩），手段是维度结构而非槽数。与 [tiling_from_capacity_and_alignment（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/tiling_from_capacity_and_alignment/strategy.md) 的分流——那条由容量与对齐解析求解 tiling；本条在既有 tiling 下重排缓冲的维度构成。与 [vector_instruction_fill_and_fold（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/vector_instruction_fill_and_fold/strategy.md) 的分流——那条打满掩码与迭代次数；本条处理缓冲维度与地址承接的分工（同源文档的另一半，平行引用）。与 [carry_layer_online_partial_merge](carry_layer_online_partial_merge.md) 的分流——那条用在线归并消掉中间层缓冲，本条保留缓冲但去掉其冗余维度。

## 5. 实施步骤

1. 列出中间缓冲的全部维度，标注哪些是被展开的迭代轴、哪些是当轮实际读写面。
2. 选出每轮计算面：确定留在缓冲里的轴集合。
3. 将迭代坐标映射到原输入/输出的合法全局偏移，中间区只分配真实在途计算面；不能用被删除维的坐标索引缩小后的缓冲。
4. 校验偏移组合覆盖被消轴的全部取值，且多核分区不冲突。
5. 同形状检查峰值分配和时延，覆盖异步在途、尾部和多核。不能保证生命周期或工作区/总时延未改善时保留原布局。

## 6. LLM 前置问题

中间缓冲的维度构成是什么、被展开的核尺寸倍数是多少？工作区是否触发过分配失败？该展开轴的数据是否需要整体驻留？多核与多缓冲复用是否有冲突风险？

## 7. 验收标准

工作区按数量级收缩且无分配失败；网络内与单算子耗时差消失；逐元素结果与展开实现等价（含边界）；多核分区下无覆盖冲突；耗时对比基线不劣化。

## 检索卡（短卡）

动作：将不需同时驻留的迭代轴从中间存储尺寸移出。
适用：展开轴造成大 workspace，但各面可在最后读取后复用。
限制：保持原输入/输出地址映射，禁止用旧逻辑索引访问缩小区；核对异步读完。
范围：中间区工作面与原迭代坐标映射。
检索词：intermediate_buffer_dimension_elision、工作区、迭代轴、最后读者。
机会：实际同时存活面远少于按迭代维展开的分配。
代价：额外偏移计算和复用等待可能限制流水。
