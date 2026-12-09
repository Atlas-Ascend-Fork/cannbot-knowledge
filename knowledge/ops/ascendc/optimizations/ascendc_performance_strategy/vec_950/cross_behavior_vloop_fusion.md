---
type: Optimization
title: "把不同行为类型的向量循环融合成一条，摊薄每轮的固定开销"
description: "多段短向量循环存在重复装载与控制开销时，合并能交错执行的循环，并保留各分支的有效范围。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/cross_behavior_vloop_fusion/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：把不同行为类型的向量循环融合成一条，摊薄每轮的固定开销

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/cross_behavior_vloop_fusion.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

剖析显示多条短向量循环反复装载相同数据、更新地址或写读中间缓冲时，先沿数据依赖找出可以交错执行的分支。共用一次外层遍历，复用已证明等价的装载、地址更新和中间值。

## 2. 性能问题模式

- 流水图上多条短循环串行，循环内指令数只有一两条。
- 向量段指令级并行度低。
- 循环之间夹着"写临时缓冲再读回"的段落。
- 向量段条数远多于逻辑上需要的条数。

## 3. 正确性红线

- 长度不同时，最长长度只决定外层迭代次数。各分支分别根据本分支的有效区间设置 load、算术和 store 掩码；仅在有效区间和掩码语义一致时共用掩码。
- 访存路径必须支持所需掩码；如果指令仍会访问整块，改用安全尾块路径或保留原循环。归约使用该分支的有效值，保持原有成对顺序。
- 融合前核对中间值所有消费者、在途读写和峰值存活量，原地写回须在同一位置的旧值读完之后。

## 4. 泛化条件

适用范围以 950 RegBase 中逐元素与归约共享循环的合法路径为例。保持各分支访存和计算有效区，并核对归约顺序与寄存器峰值。参见[融合向量循环案例](single_pass_fused_statistics_chain.md)。

适用：算子内存在多条短向量循环、循环内指令数少、且它们的数据依赖允许交错执行。

matmul 家族的迁移路径：矩阵乘后的向量尾段（逐元素缩放加行内归约加行不变系数广播）融合为一条循环；量化矩阵乘的反量化、缩放、写回三段融合。

不适用：各段存在真实依赖不能交错；融合后掩码利用率损失大于固定开销节省。

分流：与 [vf_region_fusion_discipline（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/a5/vf_region_fusion_discipline/strategy.md) 同族但不同面——那条讲融合区域的边界与块内写法纪律，本条讲"按行为类型拆出的多条循环应合并"及掩码不满的对账，两条须互引避免重复；与 [vector_instruction_fill_and_fold（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/vector_instruction_fill_and_fold/strategy.md) 分流，那条打满既有循环的掩码与迭代数，本条先减少循环条数；与 [epilogue_pre_post_split（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/epilogue_pre_post_split/strategy.md) 方向相反（那条拆开尾段），须按掩码利用率写明判据。

## 5. 实施步骤

1. 测各段的重复装载、地址更新和中间写回，并标注依赖和在途访问。
2. 以最长段确定外层次数，按各分支自己的有效范围配置 load、算术和 store 掩码。
3. 确认每条尾段访存合法。只有旧值全部读完且容量允许时才将中间结果直接写回。
4. 用不同有效长度的分支和带尾的归约核对数值、地址、载荷、占用及端到端时间。

## 6. LLM 前置问题

各行为段之间是否存在必须串行的依赖？融合后掩码用不满的比例多少、与固定开销相比是否划算？融合后临时缓冲与缓冲存活区间是否仍放得下？归约顺序是否因融合改变？

## 7. 验收标准

用 8 lane 与 4 lane 两个分支构造同一轮，检查短分支后 4 lane 是否完全屏蔽，覆盖非对齐尾轮、空尾段和归约结果。以原循环对照指令数、中间读写量、寄存器压力和端到端耗时。

这些验证须在目标设备和 SDK 上完成。证据缺失、正确性不通过或端到端无收益时，保留原路径。

## 检索卡（短卡）

动作：在保留分支边界的前提下复用向量外层遍历。
适用：算子内存在多条短向量循环、循环内指令数少、且它们的数据依赖允许交错执行。
限制：最长长度只决定外层次数，访存与计算按分支使用掩码。
范围：同数据域的向量循环体与循环控制开销。
检索词：cross_behavior_vloop_fusion、loop_restructuring、fixed_per_operation_cost、latency_exposure、fixed_cost_share、intermediate_traffic_bytes。
机会：流水图上多条短循环串行，循环内指令数只有一两条。
代价：循环融合可增加活跃值、掩码或寄存器溢出；若妨碍调度或改变语义则分开执行。
