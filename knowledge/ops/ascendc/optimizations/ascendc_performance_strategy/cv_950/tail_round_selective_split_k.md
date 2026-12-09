---
type: Optimization
title: "只对不足一轮的输出任务切 K，稳态完整输出直接写回"
description: "只对不足一轮的输出任务切 K，稳态完整输出直接写回（机制先验草案，采用前须在目标硬件对照验证）。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.tiling, topic.implementation.synchronization, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/tail_round_selective_split_k/strategy.md
  role: supporting
created_at: "2026-12-02T06:22:00Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：只对不足一轮的输出任务切 K，稳态完整输出直接写回

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/tail_round_selective_split_k.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

输出 tile 数不是可用核数的整倍数时，稳态整轮仍按独立输出分核，只有未铺满的末轮把每个输出的 K 分段交给多核，再合并部分和。这样将额外工作区、归约和同步成本限制在末轮，而非对全部输出执行切 K。这里的输出任务并行与模型服务的数据并行参数无关。现有 [multicore_split_k_with_final_reduction（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/multicore_split_k_with_final_reduction/strategy.md) 提供完整切 K 协议，本条专门改变哪些轮次付出该协议成本。

可结合[Matmul 多核切 K 调优示例](../../../guides/operator_practice/best_practices/matmul_tuning_cases/matmul_multi_core_split_k.md)核对完整流程。采用 GM 部分和时，另见[切 K 消费侧的归并派发](split_k_consumer_global_striped_merge.md)。本文比较的是哪些轮次承担该成本。

## 2. 性能问题模式

稳态核利用率高，最后少量输出任务造成大量空核；全量切 K 能铺核却增加过多部分和流量。分别记录稳态、末轮、归约耗时以及部分和字节。

## 3. 正确性红线

- 完整输出与末轮输出的归属互斥，K 分段完整覆盖有效区间；尾 M/N/K 均按真实长度处理。
- 每个切 K 输出只能加入一次 Bias；非线性及最终类型转换在完整归约后执行。
- 工作区未写槽位不可参与归约；初始化、生产完成、消费者读取及复用同步明确。
- 浮点累加顺序变化须符合容差与确定性契约；不能把直接输出与部分和视为同一存储精度。

## 4. 泛化条件

适用范围以完整 M/N 波次直接累加、较小末波采用 Stream-K 的卷积反向 MatMul 路径为例。部分和工作区和固定归并次序须随目标复验。参见[只切小末波的实现](../../../operators/direct/nn/conv/conv_3d_backprop_filter_950.md)。

机制属于通用任务调度。具体归约、原子能力和混合核实现依目标接口选择。不适用末轮已铺满、K 太短、归约代价超过空核损失或无合法精度协议的场景；不得照搬案例核数、块大小与切分数。

## 5. 实施步骤

1. 计算实际输出任务数、整轮数与末轮任务数。
2. 只为末轮枚举少量合法 K 分段数，估算计算收益与归约流量。
3. 为整轮和末轮建立互斥索引映射，并实现一次 Bias 与最终后处理。
4. 比较普通输出分核、全量切 K、末轮切 K 三条完整路径。

## 6. LLM 前置问题

末轮有几个任务和多少空核？K 分段是否足够长？部分和布局、精度和归约者是谁？哪些输出直接写回？Bias 和非线性何时执行？

## 7. 验收标准

覆盖整轮边界、短 K、尾块及多轮；结果符合精度与确定性契约。计入归约、工作区初始化和后处理后总耗时降低；末轮收益必须单列，退化区间保留回退。

## 检索卡（短卡）

动作：只对不足一轮的输出任务切 K，稳态完整输出直接写回。
适用：适用范围以完整 M/N 波次直接累加、较小末波采用 Stream-K 的卷积反向 MatMul 路径为例。
限制：完整输出与末轮输出的归属互斥，K 分段完整覆盖有效区间；尾 M/N/K 均按真实长度处理。
范围：MatMul 最后不足一轮的输出任务及 K 部分和归并。
检索词：tail_round_selective_split_k、split_k_accumulation、tail_core_idle、intermediate_traffic、tail_idle_time、workspace_peak、kernel_duration。
机会：采集定位到 tail_core_idle、intermediate_traffic 位于关键路径，且可通过 tail_idle_time、workspace_peak、kernel_duration 直接验证改善。
代价：工作区未写槽位不可参与归约；初始化、生产完成、消费者读取及复用同步明确。
