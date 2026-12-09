---
type: Optimization
title: "归约前把归约轴重排到片上最内层"
description: "归约类指令的映射效率取决于归约轴在片上轴序中的位置：归约轴落在最内层时，指令可直接沿该轴展开、按整块打满处理宽度；落在非最内层时，映射被拆到更细的层级，指令效率显著下降（同数据量下归约段耗时远高于逐元素指令，甚至重复维未使能）。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.tiling, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/reduce_axis_innermost_onchip_reorder/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：归约前把归约轴重排到片上最内层

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/reduce_axis_innermost_onchip_reorder.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

归约类指令的映射效率取决于归约轴在片上轴序中的位置：归约轴落在最内层时，指令可直接沿该轴展开、按整块打满处理宽度；落在非最内层时，映射被拆到更细的层级，指令效率显著下降（同数据量下归约段耗时远高于逐元素指令，甚至重复维未使能）。

改造是在归约输入前插入一次片内轴序重排：把切分轴留在最前，其余轴按是否属于归约轴分组成"非归约在前、归约在后"或"归约在前、非归约在后"，使全部归约退化为最内层归约。

代价是把归约轴摊到最内会破坏全局搬运的连续性——重排之后，全局搬运不再是整块连续。补偿手段是改用带步长的搬运指令：以步长参数保持搬运效率，不让搬运成为新瓶颈。配套的硬约束有一组：分块切分必须先于片上切分（顺序不可颠倒）；tiling 直接对原始形状做，不得先重排再 tiling；不需要对齐或聚合搬出；存活缓冲要按归约本身额外需求预留（比常规多一个存活节点）；必须开双缓冲；片上轴数少于三根时无需重排。已知坑还有两处：分块因子与片上因子切分不一致会出错；交叉轴序场景的切分方式需单独确认。

## 2. 性能问题模式

- 归约段耗时远高于同数据量的逐元素指令，指令映射落在非最内轴上。
- 把归约轴改到最内后归约段耗时明显下降，但搬运段耗时上升。
- 搬运连续性差时看不到重排收益（搬运成为新瓶颈）。
- 重复维未使能、归约指令被拆成窄操作。

## 3. 正确性红线

- 重排后必须逐元素等价回归；重排发生在片上，不得改变全局内存的格式契约。
- 搬运指令换成带步长形态后，其分形与步长参数须与原意一致。
- 片内重排要求被重排轴满足对齐宽度，否则首、中、尾块无法切分，必须回退。
- 若保留了非最内归约的初始化原语，会打断合轴判断，必须显式去除。
- 存活节点按归约额外需求固定（多一个），并保证双缓冲容量。

## 4. 泛化条件

适用范围以 MaxDim 的 NDDMA 路径为例。将有效归约轴重排为 UB 连续维，按目标限制核对搬运重载、跨度、尾块与片上预算。参见[归约轴重排实现](../../../operators/aclnn/math/math/max_dim_950.md)。

适用：归约类计算且有片内轴序自由度；搬运侧具备带步长搬运能力。

不适用：片上轴数少于三根；或搬运侧无法以步长形态保持效率。

边界：与 [short_tail_axis_onchip_layout_adaptation](short_tail_axis_onchip_layout_adaptation.md) 的分流——那条针对短归约尾轴的掩蔽与对齐、让向量处理单元沿长轴展开（尾块口径）；本条针对归约轴是否在最内层的指令映射层级（轴序口径），判据是瓶颈在尾块掩蔽还是归约指令效率。与 [layout_transform_hoist_to_producer（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/layout_transform_hoist_to_producer/strategy.md) 的分流——那条把布局转换上移到生产侧以删除独立转换；本条是主动在消费侧引入一次重排换归约效率，能上移到生产侧时应走那条。与 [layout_aware_contiguous_tile_partition](../cv_950/layout_aware_contiguous_tile_partition.md) 的分流——那条优先保搬运连续；本条主动牺牲搬运连续性并以带步长指令补齐，两者须联合决策（重排收益与搬运退化量对账）。与 [aiv_prepack_unaligned_nd_to_nz（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/aiv_prepack_unaligned_nd_to_nz/strategy.md) 的分流——那条做全局格式的预转换，本条只重排片上轴序、不改全局格式。与 [source_axis_traversal_dedup](source_axis_traversal_dedup.md) 的分流——遍历去重与轴序重排正交。与 [vector_instruction_fill_and_fold（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/vector_instruction_fill_and_fold/strategy.md) 的分流——那条打满掩码与迭代次数；本条改变轴的落位使归约指令能打到最内层，是那条"合轴打满"的前置手段之一。

## 5. 实施步骤

1. 确认归约段是瓶颈且归约轴不在片上最内层。
2. 确认片内轴数不少于三根、被重排轴满足对齐宽度，否则不做。
3. 在归约输入前插入"读入、片上重排、归约"链路，轴序按切分轴在前加分组的规则重排。
4. 搬运指令改带步长形态，保持分形与步长参数与原意一致。
5. 按归约需求固定存活节点并开双缓冲。
6. 复核分块因子与片上因子切分一致性，消融对比重排前后归约段与搬运段耗时。

## 6. LLM 前置问题

归约轴当前落在哪个轴位？片上轴数是否不少于三根、被重排轴是否满足对齐宽度？搬运侧是否支持带步长指令？存活缓冲余量是否够开双缓冲？分块与片上切分因子是否一致？

## 7. 验收标准

归约段耗时下降且搬运段未成为新瓶颈（端到端下降）；逐元素数值等价；分块与片上因子一致性检查通过；首、中、尾块切分正确；无保留的初始化原语打断合轴判断。

## 检索卡（短卡）

动作：在片上归约前将归约轴重排到最内层，使归约指令沿连续内存高吞吐执行。
适用：归约类计算且有片内轴序自由度；搬运侧具备带步长搬运能力。
限制：重排后必须逐元素等价回归；重排发生在片上，不得改变全局内存的格式契约。
范围：向量归约前的片上布局及最内层有效轴。
检索词：reduce_axis_innermost_onchip_reorder、onchip_layout_transform、axis_form_mismatch、strided_access_inefficiency、stage_time_share、vector_instruction_count。
机会：归约段耗时远高于同数据量的逐元素指令，指令映射落在非最内轴上。
代价：片内重排要求被重排轴满足对齐宽度，否则首、中、尾块无法切分，必须回退。
