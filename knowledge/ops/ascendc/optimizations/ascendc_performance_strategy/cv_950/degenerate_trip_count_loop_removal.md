---
type: Optimization
title: "内层循环次数退化为零或一时去掉循环壳，改为无循环直算"
description: "在真实 trip count 为 0 或 1 时裁掉向量循环壳，保留空语义和单次掩码。"
tags: [task.optimization, topic.implementation.pipeline, topic.precision, topic.memory, topic.programming_model.execution_unit.scalar]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/degenerate_trip_count_loop_removal/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：内层循环次数退化为零或一时去掉循环壳，改为无循环直算

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/degenerate_trip_count_loop_removal.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

向量段按通用写法保留两层循环与每轮的掩码更新、循环控制，而网络用例里内层大多只迭代一次甚至零次：循环控制、掩码递减与分支判断的固定开销全压在一次迭代上，指令级并行度掉到零头，且这类开销不随数据量摊薄——耗时与数据量弱相关，小形状上尤其明显。

改造是把"内层次数为一"识别出来（编译期常量，或极便宜的运行期特化分支），走无循环的直算路径；次数为零的分支直接去掉循环包装。算法不变，省掉的只是循环壳。

反事实：不特化则每次调用都付一遍循环壳的固定成本，通用循环对极端退化取值还会引入无意义的分支与掩码更新。

边界：特化分支会增加代码量与取指足迹（可能反噬指令缓存），须与小形状一起回归；分支判据必须廉价，否则特化本身的判断成本抵消收益。

## 2. 性能问题模式

- 向量段指令级并行度极低而指令数正常。
- 循环次数分布集中在零与一。
- 耗时与数据量弱相关，小形状用例明显更差且差值近似常数。
- 流水图上尾段呈"一条指令加一大段控制"的形状。
- 向量循环判据：目标编译后的循环进出若产生可测固定开销，内层次数为一而外层次数多时，内层向量循环本身成为瓶颈（循环停顿计数升高）。
- 实例（弱）：小尾轴归一路径的内循环只跑一次，每轮进出开销白付。
- 同族线索：循环体只执行一次的循环列入待优化清单，与规格退化同判。

## 3. 正确性红线

- 去掉循环后掩码必须按真实长度设置（尾块不得少掩）。
- 特化分支与通用分支的结果必须逐元素一致。
- 零次分支保留必须的初始化、空归约值、输出及握手；不得触发原循环未执行的读写。

## 4. 泛化条件

适用：向量或尾段的循环上界在网络实际形状下普遍退化为零与一的任意算子。

matmul 家族的迁移路径：矩阵乘融合尾段按行或按块的向量循环、量化参数推进循环、分组矩阵乘的小分组循环。

不适用：循环次数在目标场景普遍大于一（特化无收益）；代码量或取指已经紧张。

分流：与 [vector_instruction_fill_and_fold（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/vector_instruction_fill_and_fold/strategy.md) 互补——那条让循环填满（掩码与迭代次数打满），本条在填不满时干脆去掉循环壳；与 [scalar_and_icache_footprint_trim](scalar_and_icache_footprint_trim.md) 相邻，都靠特化裁剪，本条针对退化次数；与 [epilogue_pre_post_split（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/epilogue_pre_post_split/strategy.md) 分流，那条拆尾段结构而非消循环。

## 5. 实施步骤

1. 统计各形状下内层循环次数的分布。
2. 确认零与一的占比与对应的并行度损失。
3. 为次数等于一加特化分支（无循环直算），次数为零去循环包装。
4. 回归 0、1、2 次与真实尾掩码，检查机器码是否仍有循环。记录循环停顿、取指足迹和总耗时；无净收益时回退通用循环。
5. 抽查两个分支的结果一致性。
6. 向量循环版本同样适用：内层次数为一且外层多时优先直算化，并复核循环停顿计数与取指足迹。

## 6. LLM 前置问题

目标场景内层循环次数分布如何（零与一各占多少）？特化带来的代码量增长是否影响取指？判据是编译期常量还是运行期条件？

## 7. 验收标准

退化场景的指令级并行度显著上升、小形状端到端改善；两个分支结果一致；无新的取指或指令缓存回归。

## 检索卡（短卡）

动作：对真实循环次数为 0 或 1 的分支省去循环控制。
适用：向量尾段频繁命中 0/1 次且控制开销可测。
限制：零次保留原空语义和握手；一次掩码按实际有效长度。
范围：循环控制，不改变单次算术。
检索词：degenerate_trip_count_loop_removal、单次循环、零长度、尾掩码。
机会：机器码上循环控制占小形状较大比重。
代价：额外分支与代码体积可能抵消循环节省。
