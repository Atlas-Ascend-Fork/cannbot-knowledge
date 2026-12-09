---
type: Optimization
title: "链式 GEMM 的 M-block 归属调度，第一阶段只算一次"
description: "将同一 M-block 的所有 N 消费块交给同一组复用第一阶段结果，并核算可用并行度。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.tiling]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/chained_gemm_mblock_ownership/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：链式 GEMM 的 M-block 归属调度，第一阶段只算一次

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/chained_gemm_mblock_ownership.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

两阶段 GEMM 链（FFN 的 GEMM1→激活→GEMM2、QKᵀ→softmax→PV、SwiGLU 等）若按最终输出 `(mi, ni)` tile 分任务，每个核独立跑完整链条，则同一 M-block 的 GEMM1 会被每个 N 输出 tile 各算一遍，冗余倍数等于 nBlocks。nBlocks 越大，重复计算越严重，时间线上表现为第一阶段算力被成倍浪费。

改造是 M-block 归属调度：把 mBlocks 个 M-block 轮流分给各核 group，每个 group 独占该 M-block 的全部 N 输出 tile。GEMM1 对每个 M-block 只算一次，中间的激活结果在 group 内被所有 ni tile 复用，GEMM2 只遍历本 group 的 ni。可并行的 M-block 组数以可用组数与 mBlocks 的较小者为上限；每组实际参与核按目标实现确认。

反事实：按输出 tile 分任务时，GEMM1 总计算量 = mBlocks × nBlocks 份；归属调度后 = mBlocks 份，GEMM2 计算量不变。减少的是重复计算次数；实际收益受组并行度、中间流量和第二阶段代价制约。

边界：从独立输出 tile 派发改为组级 M-block 派发后，独立组数受 mBlocks 约束。当 mBlocks 小于核数时，多出来的核无事可做，小 shape 下可能出现回退；此时需要 N-split 生产/消费切分（把第一阶段按 N 切给多个生产者核，消费者按 N 列块领取）或按 M-block 内再切分。此外，本条只消除重复计算，中间结果仍经全局内存往返；片上链式是另一条独立优化。

## 2. 性能问题模式

- 时间线上第一阶段 GEMM 的耗时随输出 N 的分块数增长，而不是随其真实计算量增长。
- 大 N1、大 nBlocks 的 case 明显慢，nBlocks 越大越病态。
- 各核重复计算同一 M-block 的第一阶段，Cube 利用率被冗余工作占满。
- 中间结果被写读多次，但这不是主因；主因是重复计算。

反向判据：nBlocks 很小（如 =1），或 mBlocks 远小于核数且无法再切分，则收益有限或为负。

## 3. 正确性红线

- 归属关系必须完备且互斥：每个 M-block 恰好属于一个 group，每个输出 tile 恰好被一个 group 处理，不重不漏。
- 中间结果在 group 内复用时，其生命周期必须覆盖该 group 的所有 ni；不能在被消费完前被覆盖。
- group 内的 GEMM2 读取的 h 必须是已完成激活的版本；激活与 GEMM2 之间需要正确的同步，不能靠时间顺序假设。
- 若中间结果经全局内存传递，写回与读取之间需要 release/acquire 语义；跨核可见性不能依赖普通读写。
- 尾 M-block、尾 N tile 和空 group 必须覆盖；组数和实际参与核数分别推导，组内有多个核时禁止把组数直接写成 launch 核数。
- 浮点累加顺序不因调度改变；若改变，精度契约重新验证。

## 4. 泛化条件

适用：

- 两阶段（或多阶段）GEMM 链，第一阶段输出被第二阶段多个 N tile 消费。
- nBlocks 较大，重复计算的冗余倍数显著。
- mBlocks 足以填满目标核数，或可配合 N-split 补齐并行度。

不适用 / 需退回：

- nBlocks=1，或第一阶段输出只被一个 tile 消费。
- mBlocks 远小于核数且无法再切分，核利用不足抵消收益。
- 阶段间存在跨 M-block 的全局归约，无法按 M-block 独立成链。

与 [multicore_split_k_with_final_reduction（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/multicore_split_k_with_final_reduction/strategy.md) 的分流：后者沿 K 切分并做最终归约；本条沿 M 归属、保持每链独立。与 [mn_multicore_partition（A3）](../cv_a3/mn_multicore_partition.md) / [mn_multicore_partition（950）](mn_multicore_partition.md) 的分流：后者是一般矩阵乘的核间划分；本条针对「第一阶段被多 N tile 重复消费」的链式结构。与 [cv_handoff_pipeline（A3）](../cv_a3/cv_handoff_pipeline.md) / [cv_handoff_pipeline（950）](cv_handoff_pipeline.md) 的分流：后者是 Cube/Vector 的流水交接；本条是跨阶段任务的归属与复用。

## 5. 实施步骤

1. 在时间线上量化第一阶段被重复计算的倍数（对照 nBlocks）。
2. 改写调度器：mBlocks round-robin 分给核 group，每 group 处理完整 ni 列块。
3. 明确中间结果的驻留位置、生命周期与跨核可见性协议。
4. 根据目标组配置计算实际 launch 核数和各核角色，核对空组和尾块；无工作的参与者依协议完成必要握手。
5. 对 mBlocks < 核数的形状评估 N-split stage-split 或回退。
6. 比较重复计算量、第一阶段耗时、端到端与核利用率。

## 6. LLM 前置问题

链式结构的第一阶段输出被多少个 N tile 消费？nBlocks 与 mBlocks 各是多少、核数多少？中间结果放在片上还是全局内存、可见性如何保证？mBlocks 不足时是否有 N-split 方案？尾块和空 group 如何处理？

## 7. 验收标准

第一阶段每个独立 M-block 仅计算一次，端到端稳定改善；输出满足原数值合同（要求逐位一致时逐字节验收）；中间结果的同步与生命周期无竞态；mBlocks < 核数的形状无显著回退，否则启用 N-split 或回退原调度。

## 检索卡（短卡）

动作：每组独占 M-block，复用该块第一阶段结果处理所有 N 输出 tile。
适用：链式 GEMM 中同一第一阶段结果被多个输出 tile 重算。
限制：证明输出独占和中间量发布、消费、回收；按真实组配置计算核数。
范围：跨 GEMM 阶段的 M-block 归属和复用。
检索词：chained_gemm_mblock_ownership、M-block、重复计算、中间量、group。
机会：第一阶段执行次数随输出 N tile 数增加。
代价：独立组数减少，中间结果的存活与发布成本可能抵消收益。
