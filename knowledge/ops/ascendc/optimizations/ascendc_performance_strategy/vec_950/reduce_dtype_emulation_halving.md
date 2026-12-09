---
type: Optimization
title: "归约指令覆盖缺口下的等价模拟——逐轮对折与非归约轴折进重复维"
description: "硬件归约指令对数据类型有覆盖表：某些类型有专用归约指令，某些类型缺失或降级。缺失时归约只能等价模拟：把归约轴按'逐轮对折'展开成成对比较序列——每轮把相邻两半逐元素比较取极值（或求和），长度减半，直到收敛到单元素，轮数等于归约长度的对数。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/reduce_dtype_emulation_halving/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：归约指令覆盖缺口下的等价模拟——逐轮对折与非归约轴折进重复维

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/reduce_dtype_emulation_halving.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

硬件归约指令对数据类型有覆盖表：某些类型有专用归约指令，某些类型缺失或降级。缺失时归约只能等价模拟：把归约轴按"逐轮对折"展开成成对比较序列——每轮把相邻两半逐元素比较取极值（或求和），长度减半，直到收敛到单元素，轮数等于归约长度的对数。

朴素模拟的代价很高：每个非归约元素都要独立跑完整轮数，且中间结果需要临时空间。两点改造把代价压下来：其一是把非归约轴折进每轮的重复维，让一条指令在每轮覆盖多个非归约元素，指令数按非归约轴宽度成倍减少；其二是中间缓冲按归约长度分桶：大批量形状固定取"非归约轴宽 × 最大块长"，小归约长度按桶降档，避免按最大长度恒定申请导致分配失败或浪费。

剩余代价是跨车道边界的重组：对折到同一向量内跨不进的部分需要标量拼接，仅必要轮次保留。准入约束有两类：归约轴必须先对齐到块粒度（对折序列依赖对齐切分）；纯动态形状因临时空间固定为"非归约轴宽 × 最大块长"而需要归约长度门槛，动静合一的路径可按桶放宽。该模拟通常由编译期开关或属性控制，关闭时回退到朴素实现。

## 2. 性能问题模式

- 某类型上归约被拆成大量窄操作；同数据量下归约耗时远高于逐元素指令。
- 非归约轴很宽而每轮重复维覆盖元素少，宽度利用不足。
- 临时空间按最大归约长度恒定申请，出现分配失败或明显浪费。
- 开启该模拟后指令数成倍下降。

## 3. 正确性红线

- 跨车道重组的赋值顺序必须保持元素对应关系，不得错位。
- 对折必须覆盖到单元素，不得提前截断。
- 对齐填充值必须是归约的幺元（求最大用最小可表示值、求最小用最大可表示值、求和用零）。
- 纯动态路径的长度门槛是硬约束，低于门槛必须回退，不得越界申请。
- 临时空间分桶后的容量必须与实际轮次匹配（双向红线：少算即越界）。

## 4. 泛化条件

适用：目标类型上归约指令缺失或降级；归约轴可对齐；非归约轴宽度足够折进重复维。

不适用：目标类型有原生归约指令；或归约长度过短（对折轮数少，模拟无优势）。

边界：与 [vector_reduction_fold_structure（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/vector_reduction_fold_structure/strategy.md) 的分流——那条是折叠并行结构（破依赖、多路部分和）；本条是指令覆盖缺口下的模拟路径（为何必须折、折多少轮、容量与对齐门槛），系"不得不折"而非"折得更快"。与 [reduce_axis_min_granularity_alignment（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/reduce_axis_min_granularity_alignment/strategy.md) 的分流——那条是最小粒度对齐与尾块谓词；本条是对折轮次结构与非归约轴折进重复维，且对齐是本条的前置条件。与 [reduce_direction_dn_for_rowwise（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/reduce_direction_dn_for_rowwise/strategy.md) 的分流——那条改变归约方向的组织方式，本条在给定方向上做等价模拟。与 [vector_instruction_fill_and_fold（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/vector_instruction_fill_and_fold/strategy.md) 的分流——那条打满掩码与迭代次数，本条处理指令缺失时的替代序列。与 [small_shape_fully_resident_template（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/small_shape_fully_resident_template/strategy.md) 的分流——临时空间按长度分桶属容量门控分档，与该条的容量门控同族，但对象是工作区而非驻留模板。

## 5. 实施步骤

1. 确认目标类型的归约指令覆盖情况与降级行为。
2. 把归约轴对齐到块粒度。
3. 按归约长度分桶给临时空间（动静合一）或固定最大块长并设长度门槛（纯动态）。
4. 构造逐轮对折的比较序列，把非归约轴折进每轮重复维。
5. 仅必要轮次保留跨车道标量重组。
6. 用开关或属性控制并使能保底回退，回归指令数、耗时与结果一致性。

## 6. LLM 前置问题

目标类型是否有原生归约指令？归约轴能否对齐到块粒度？归约长度的范围是多少、是否走动态路径？非归约轴宽度是否足够折进重复维？临时空间预算多少？

## 7. 验收标准

指令数成倍下降、归约段耗时下降；结果逐元素一致（含边界值与对齐填充）；临时空间不超预算、无分配失败；静态路径无回归；开关关闭时行为与升级前一致。

## 检索卡（短卡）

动作：在目标 dtype 缺少原生归约指令时，通过逐轮对折与非归约轴折入重复维完成等价向量归约。
适用：目标类型上归约指令缺失或降级；归约轴可对齐；非归约轴宽度足够折进重复维。
限制：跨车道重组的赋值顺序必须保持元素对应关系，不得错位。
范围：目标 dtype 缺少原生归约时的向量对折和尾部合并。
检索词：reduce_dtype_emulation_halving、capability_fallback_routing、capability_gap、slow_instruction_throughput、workspace_pressure、vector_lane_utilization、workspace_peak、instruction_count。
机会：某类型上归约被拆成大量窄操作；同数据量下归约耗时远高于逐元素指令。
代价：纯动态路径的长度门槛是硬约束，低于门槛必须回退，不得越界申请。
