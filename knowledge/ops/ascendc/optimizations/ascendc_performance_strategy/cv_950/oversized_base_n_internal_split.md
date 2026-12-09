---
type: Optimization
title: "逻辑块超过结果缓冲容量时，由矩阵乘内部切分输出"
description: "仅在目标接口支持分段输出时，将较大逻辑 N 块拆成实际容量内的物理子块。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.tiling]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/oversized_base_n_internal_split/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：逻辑块超过结果缓冲容量时，由矩阵乘内部切分输出

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/oversized_base_n_internal_split.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

结果缓冲容量常被当作分块的硬上限：逻辑块超过它，上层就只能一次处理更小的输出尺寸。容量在这里从「收益边界」变成了「结构边界」——上层被迫按小块循环，逐块做更新类计算，重复量随块数放大。

改造是把切分下沉：逻辑块尺寸不再受结果缓冲容量硬限，矩阵乘内部按输出方向把结果分块输出到片上向量侧，上层一次拿到更大的逻辑块，以更粗的粒度组织后续处理，重复更新次数随之下降。原文的场景正是代价与收益的直接对照——上层逐块做注意力类更新，块越大重复越少。

反事实：若上层处理与小输出尺寸无关（没有逐块更新），该支持没有收益；若片上没有余量接住多次输出，切分也无处落地。

边界：内部多次输出会增加搬出次数；多次落点的片上空间与双缓冲容量要重新校核；若内部接口从一次产出整块变为多个子块，显式更新消费粒度和完成事件，算子对外 shape 和布局保持不变。

## 2. 性能问题模式

- 上层按小块循环时出现大量重复的更新类计算，块数越多重复越多。
- 结果缓冲容量成为分块求解的硬边界，tiling 在容量处被截断。
- 打通内部切分后，上层重复更新次数下降、端到端耗时下降。
- 已知劣化模式表可作判据样例：输入列块取满整个 N 全长时，矩阵计算占比仅一成四、搬入占比三成四，实际落到标量受限且内层迭代暴增（目录另记一例内层迭代由三万四千五百六十降到十六）——这类形态正是「逻辑块超过容量后由上层切小」的反面，应先查是否该走内部切分。

## 3. 正确性红线

- 内部切分后各子块的累加与更新顺序必须与整块语义等价；顺序敏感的处理需专门验证。
- 计算与写出均按实际物理子块检查目的地址、有效尾 N 与累加器峰值；发布对应子块完成后才允许消费。跨 N 更新仍须等完整逻辑域，不能对每个子块重复推进状态。
- API 若不支持合法子块累加和分段完成通知，保持原外层小块；不得向硬件传超容量的物理 baseN。

## 4. 泛化条件

适用：结果缓冲容量限制分块、且上层有按块重复计算的矩阵计算形态。

matmul 家族的迁移路径：矩阵乘允许逻辑输出块超过结果缓冲容量、由内部多次输出；分组矩阵乘在小分组上收益有限，需按组核对；量化矩阵乘需同步放大缩放与反量化缓冲以容纳多次输出。

不适用：上层没有按块重复计算；片上没有余量接住多次输出。

判据样例库：已知劣化模式表（输入取满列块陷阱、内层迭代暴增等）可作为预检清单；命中该类模式先按本条校核内部切分，再考虑标量优化。

分流：与 [nominal_block_long_edge_resplit（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/nominal_block_long_edge_resplit/strategy.md) 同为「超限块再切」，但那条是上层把长边再切一次以适应容量，本条是内部切分以放宽上层粒度；容量界见 [cube_supply_rate_row_block_floor（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/cube_supply_rate_row_block_floor/strategy.md)；容量求解见 [tiling_from_capacity_and_alignment（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/tiling_from_capacity_and_alignment/strategy.md)。

## 5. 实施步骤

1. 确认上层重复计算的粒度来源，明确大逻辑块能减少多少次更新。
2. 打通内部切分输出路径，明确上层可见的单次输出尺寸语义。
3. 调整片上落点与双缓冲容量，接住多次输出。
4. 覆盖尾子块、空任务、依赖整域的更新和多轮槽复用；比较上层更新、写出次数和完整耗时，失败或收益不稳则回退外层分块。

## 6. LLM 前置问题

容量约束当前卡在哪一级？上层重复计算能否随逻辑块增大而减少？内部切分的子块顺序是否影响语义？片上余量是否够接住多次输出？

## 7. 验收标准

上层重复更新次数下降、端到端耗时下降；结果与整块实现数值等价；片上容量与同步验证通过。命中已知劣化模式（输入列块等于 N 全长）的用例不得直接判为标量瓶颈，须先按本条校核内部切分。

## 检索卡（短卡）

动作：将一个逻辑 N 区间按合法物理容量分段计算和输出。
适用：外层小块导致可证的重复更新，目标 API 支持分段。
限制：逻辑域与物理块分离；逐子块发布，整域依赖保持原时序。
范围：内部 N 切分及调用侧交接。
检索词：oversized_base_n_internal_split、逻辑 N、结果缓冲、分段输出。
机会：减少重复的外层更新。
代价：写出次数和事件增加，可能抵消收益。
