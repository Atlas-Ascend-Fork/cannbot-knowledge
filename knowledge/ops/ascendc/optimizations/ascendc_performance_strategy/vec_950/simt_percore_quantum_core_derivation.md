---
type: Optimization
title: "小形状向量兜底按访存粒度选择核数"
description: "将单核工作量向上对齐到访存粒度，再按总元素数反推有效核数；多余核退出，尾段按剩余元素处理。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.tiling, topic.implementation.synchronization, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/simt_percore_quantum_core_derivation/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：小形状向量兜底按访存粒度选择核数

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/simt_percore_quantum_core_derivation.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

现状是按核数均分总量。代价有两头：每核元素数不是向量粒度的整数倍时，尾段走非对齐路径或部分掩蔽，每次访问打不满向量宽度；核数太多时每核不足一个波前，多核收益被启动与同步开销吃掉。

设总元素数为 N，向量访问粒度折算为 Q 个元素（Q > 0）。N = 0 时按原算子的空输入约定处理。0 < N ≤ Q 时只分配一个有效工作块。N > Q 时，先把候选单核工作量向上对齐到 Q 的整数倍，再用总量除以对齐后的工作量并向上取整，得到有效核数。粒度随元素宽度变化（窄类型对齐所需元素数更多）。

反事实：不设每核粒度下限，小形状在"多开核"与"非对齐尾块"两头同时亏损。

每核元素量子由目标线程组、访存合并粒度、dtype 与指令要求推导，实到核数由任务总量和合法单核体量反推，不固定为某个元素数。

边界：启动核数超过有效核数时，多余核在数据访问前退出。Device 若重新推导分核参数，所得有效核数和各块的起止元素须与 Host 计算结果相同。尾块按实际剩余元素处理。

## 2. 性能问题模式

- 大量核几乎空跑（单拍即完）；尾核耗时与满核相当。
- 小形状耗时随核数增加而变差；每次访问未打满向量宽度。
- 核数扫描曲线在小形状上非单调。

## 3. 正确性红线

- 空输入按原算子约定处理，单工作块分支覆盖整个区间 [0, N)。仅在分母为正时计算分核。
- 多余核在数据访问前返回，尾段按实际元素数限界。
- Host 与 Device 对同一输入须给出相同的有效核数和分区边界，各有效区间连续覆盖 [0, N)，且互不重叠。

## 4. 泛化条件

适用范围以 Take 的线程粒度对齐后反推活跃核为例。保持小于粒度的单核退化分支和尾核真实区间。参见[按每核粒度反推核数](../../../operators/aclnn/nn/index/take_950.md)。

适用：矩阵家族中走向量兜底路径的小形状（退化形态路由、小批、内层极小），以及一切"每核工作量可整数分块"的多核切分。迁移形态（弱，来源 noncaseA 其余机制）：单指令多线程移植的三要素为逐指令改写、线程数调优、片上缓存大小；本条对应其中的线程数调优一面。

不适用：计算核按矩阵块切分（块粒度自身已对齐）的场景。

边界：与 [core_count_realization_divisibility](core_count_realization_divisibility.md) 的分流——那条讲整除性与核数优势兑现率，本条给出细粒度路径的具体定尺公式与退化保护。与 [core_target_judgement_gap（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/core_target_judgement_gap/strategy.md) 的分流——那条诊断核数目标判据缺口，本条在判据已定后给出量化分配公式。与 [aligned_transfer_granularity（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/aligned_transfer_granularity/strategy.md) 的分流——那条是搬移长度对齐，不涉及核数反解。与 [weighted_varlen_block_partition（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/weighted_varlen_block_partition/strategy.md) 的分流——那条按块代价加权，不适用于均匀粒度。

## 5. 实施步骤

1. 验证目标访问粒度，按数据类型折算为正整数 Q。
2. 先处理空输入和 0 < N ≤ Q 的单工作块分支。
3. 对 N > Q 选取正整数候选核数 P。先计算 ceil(N / P)，再向上对齐到 Q 的整数倍，得到单核工作量 B。
4. 有效核数为 ceil(N / B)。编号为 i 的有效工作块处理 [i × B, min((i + 1) × B, N))，其余核在数据访问前退出。

## 6. LLM 前置问题

向量最小访问粒度是多少字节？元素宽度？当前分核是均分还是按块？尾核如何处理？核数上限与实到核数是否一致？

## 7. 验收标准

覆盖 N = 0、0 < N < Q、N = Q、N = Q + 1，以及多工作块整除和带尾段的样本。对照 Host 和 Device 实际使用的有效核数和分区边界，确认分区完整、无重叠、无越界。对照原方案验证输出、访存利用率与目标小形状端到端耗时。记录 Q 的规格依据和候选核数。

## 检索卡（短卡）

动作：将单核工作量向上对齐到访存粒度，再用总元素数反推有效核数。
适用：小形状矩阵的向量兜底路径，以及受访存粒度约束的均匀分核。
限制：空输入按原算子约定处理；正元素数不超过一个粒度时使用单工作块；多余核提前退出，尾段按实际元素数限界。
范围：小形状的 SIMT 工作块、访存对齐与启核选择。
检索词：小形状启核、向量访问粒度、尾段掩码、单核工作量、SIMT 核数。
机会：小形状下多数核很快完成，或尾段掩码导致向量访问利用率偏低。
代价：对齐工作量可能减少有效核数或扩大末块，需要比较访问利用率与最慢核完成时间。
