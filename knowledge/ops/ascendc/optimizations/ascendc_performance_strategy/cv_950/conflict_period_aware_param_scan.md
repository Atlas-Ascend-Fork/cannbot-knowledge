---
type: Optimization
title: "参数搜索步长细化到硬件冲突周期以下，避开搜索盲区"
description: "按对齐后的实际地址相位枚举合法候选，避免粗扫描漏掉可行的缓冲落点。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.tiling, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/conflict_period_aware_param_scan/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：参数搜索步长细化到硬件冲突周期以下，避开搜索盲区

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/conflict_period_aware_param_scan.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

在目标访问模式存在已确认的存储体相位周期时，特定地址和步长组合可能造成冲突。若参数搜索按粗步长扫描（或只试解析最优值一次），而步长恰好是冲突周期的整数倍，则候选集全部锁定在同一相位上，搜索永远采不到可行解，表现为"所有候选都冲突"而回落次优路径——真正可行的参数存在却从未被采到。

改造是在合法对齐和容量范围内枚举真实地址的不同相位，按目标已证实的冲突规则筛选。对齐后相位重复的候选去重。

反事实：不细化步长，参数采样与冲突周期成倍数关系时相位被锁定，扫再多的点也采不到可用点。

边界：细化步长会增大搜索成本，需限定范围与候选上限；若存在解析式可直接求解可行域，优先解析而非搜索；冲突判据必须用对齐后的字节步长（先向上对齐到子粒度再判相位）；搜索失败回落的路径必须与基线一致；细化后不得把参数搜到越界或超容量区。

## 2. 性能问题模式

- 某参数取整后性能时好时坏、呈周期性。
- 粗步长扫描"全部候选都冲突"；细步长能采到粗步长采不到的可行点。
- 同一算法在不同行长或步长残差下差异巨大。
- 搜索差值落在噪声量级：同配置先后两次结论翻转，源库「性能问题模式」历史实例的差值仅 0.054 μs（2.1%）和 0.082 μs（1.2%）；切换工具链后个别基线分别漂移 +11.8% 和 +7.7%。这些数据仅用于设计对照，目标设备须重测——先量噪声底、跨工具链重测基线，再判扫描优劣。

## 3. 正确性红线

- 冲突判据必须用对齐后的字节步长（先向上对齐到子粒度再判相位）。
- 搜索出的参数仍需通过原有正确性与容量校验。
- 搜索失败回落的路径必须与基线一致。
- 细化步长不得把参数搜到越界或超容量区。

## 4. 泛化条件

适用：矩阵家族的片上缓冲落点与步长选择（缓冲间距、索引步长、多块访问的体落点），以及任何"参数扫描加冲突判据"的分块搜索。

不适用：参数由解析式唯一确定；无存储体冲突的路径。

边界：与 [ub_bank_staggered_instruction_access](ub_bank_staggered_instruction_access.md)、[ub_bank_staggered_pipeline_buffers](ub_bank_staggered_pipeline_buffers.md)、[l1_bank_staggered_mte1_buffers](l1_bank_staggered_mte1_buffers.md) 的分流——那几条是"错开落点"的具体做法，本条是"搜索策略的采样粒度"，保证能采到错开解。与 [tiling_block_bank_phase_alignment（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/tiling_block_bank_phase_alignment/strategy.md) 的分流——那条把块尺寸与对齐相位钉回无冲突组合（相位口径），本条记录实际覆盖的相位（采样口径）。与 [tiling_from_capacity_and_alignment（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/tiling_from_capacity_and_alignment/strategy.md) 的分流——那条由容量与对齐解析求解，与本条互补（能解析则不搜）。

## 5. 实施步骤

1. 写出冲突判据公式（对齐后字节步长与周期、子粒度的相位关系）。
2. 先还原实际分配后地址，再列合法相位覆盖。线性步进 d 与周期 P 只有在完整扫描时才覆盖 P/gcd(P,d) 种相位；对齐或预算截断后按枚举结果核验。
3. 以固定候选预算对照实测选优；仅在排序目标单调且有依据时首个命中即停。
4. 搜索失败回落原路径并记录（用于盲区诊断）。
5. 用"粗步长对细步长"对照实验证明盲区存在。
6. 把判据与步长约束固化在选参逻辑旁。

## 6. LLM 前置问题

是否有冲突判据公式？搜索步长与冲突周期是什么关系？是否存在"有可行解却扫不到"的现象？搜索成本上限是多少？

## 7. 验收标准

细步长能采到粗步长采不到的可行参数；命中路径优于回落路径；搜索成本在预算内；回归一致。

## 检索卡（短卡）

动作：列出对齐后真实可达相位，对照当前粗扫描遗漏的合法候选。
适用：访问性能随地址相位变化，基线采样可能反复命中同类冲突。
限制：原容量、地址、布局约束全部保留；周期和冲突规则由目标证据支持。
范围：缓存或片上缓冲参数的实际相位采样。
检索词：conflict_period_aware_param_scan、bank_conflict_count、对齐、相位覆盖。
机会：相同工作量下仅改变实际 stride 或基址即可复现冲突变化。
代价：扩大候选会增加 Host 或离线调参时间；记录噪声和预算。
