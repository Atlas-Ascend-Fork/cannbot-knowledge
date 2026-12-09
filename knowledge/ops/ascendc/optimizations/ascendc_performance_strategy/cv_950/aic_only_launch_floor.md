---
type: Optimization
title: "按工作量推导只启用 AIC 的启动核数下限，避免空 AIV 陪跑"
description: "小形状的纯 Cube 任务可对照原 MIX 验证纯 AIC 启动开销，保留原有供数、初始化与输出归属。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.tiling, topic.implementation.synchronization, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/aic_only_launch_floor/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：按工作量推导只启用 AIC 的启动核数下限，避免空 AIV 陪跑

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/aic_only_launch_floor.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

固定开销主导的微小算子里，设备时间的大部分不是计算，而是「每个核被调度起来执行本 kernel」的启动地板：核阵列初始化、任务类型分发、AIV/AIC 之间的同步与消息通道、每核的标量与参数装载。MIX 的实际启动与初始化成本由目标运行时和任务配置决定；即使算术都在 Cube 上，也要检查 AIV 是否仍参与。

改造是在任务确实只含矩阵计算时，把 kernel 的任务类型显式收窄为 AIC_ONLY：不启动 AIV、不建立跨 AIC/AIV 的同步与消息通道，设备侧只保留 Cube 所需的调度与供数。若目标运行时确实省去了 AIV 的调度和交接，可能降低小形状设备时间；由同一计算路径的两种启动配置对照确认。

反事实：保持原任务类型时，kernel 时间在小 shape 上近似与计算量无关，形状扫描曲线出现一段平台；若启动成本归因成立，收窄后应能观察到小形状耗时下降。形状分界由实测确定。

边界：本条只压启动地板，不减少任何计算或搬运；若 kernel 里还有必须由 AIV 完成的初始化、后处理、清零或布局整理，不能直接改成 AIC_ONLY，应先把这些工作移出或证明可由 Cube 侧完成。任务类型不是性能开关：声明与实际计算不符会得到错误结果或运行时失败。

## 2. 性能问题模式

- 形状扫描显示 kernel 时间在微小 shape 上有一段近水平平台，平台高度与 shape 几乎无关。
- 时间线上 Cube 利用率很低，标量/调度段占比高，固定开销占比（固定成本 ÷ 总时长）显著。
- 保持形状和实际计算一致，对照 MIX 与 AIC_ONLY 的耗时，验证启动开销是否可归因于任务类型。
- 减小 grid 或减少参与核数收益有限，说明瓶颈不是并行度而是每核启动地板。

反向判据：大 shape 上若计算已占主导，优先处理计算瓶颈。有必需的向量工作时保留原任务类型。

## 3. 正确性红线

- 任务类型必须与 kernel 内实际存在的计算单元一致；存在 AIV 专有指令、向量后处理或 AIV 侧 workspace 初始化时不得改为 AIC_ONLY。
- 改任务类型前逐项核对原 AIV 的生产和消费责任。只有证明对应依赖已消失或由新路径完整承接，才能移除原交接；仍需核间同步时保留支持该协议的核型。
- 输出范围、尾块和 workspace 的初始化责任要重新归属；不能因为「没有向量核」就默认输出已清零。
- 每核标量参数装载、tiling 读取和地址计算仍必须完整；收窄任务类型不减少这些义务。
- 改 KERNEL_TYPE_AIC_ONLY 前须确认不存在任何核间同步原语（含 AIC↔AIC 的归约/写交叠协议）；需要核间同步的场景改用 KERNEL_TYPE_MIX_AIC_1_0 并重新验证；任务类型变化不得改变输出归属。

## 4. 泛化条件

适用范围限于原任务图只有 Cube 计算、没有 AIV 消费或跨核通知依赖的 Kernel。按目标核型设置和实际 AIC 数推导 BlockDim。启动耗时按形状单测。参见[核型与平台接口](../../../apis/simd_api/basic_api/kernel_tiling/set_kernel_type.md)。

适用：

- 微小 shape、固定开销主导，kernel 时间与计算量明显脱节。
- 计算可完全由 Cube 完成，AIV 只承担交接、消息或空转。
- 目标 SDK 提供显式任务类型选择，且 AIC_ONLY 路径的供数、同步和尾块语义已被验证。

不适用 / 需退回：

- 存在真实向量计算、向量后处理或必须由 AIV 完成的初始化。
- 大 shape，计算已主导，启动地板占比可忽略。
- 目标平台的任务类型只由框架自动推导、无法显式选择；此时应改查启动配置或模板路由，而不是伪造任务类型。

与 [cube_only_matmul_execution（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/cube_only_matmul_execution/strategy.md) 的分流：后者处理「去掉向量侧消息与交接开销」的接口选择；本条处理「任务类型本身带来的每核启动地板」，两者可同时成立，但必须分别归因。

## 5. 实施步骤

1. 做 shape 扫描，确认小 shape 平台和固定开销占比；记录 Cube 利用率与标量占比。
2. 列出 kernel 内所有 AIV 侧动作，逐项判断能否移出或删除。
3. 选择目标 SDK 支持的任务类型枚举，建立 AIC_ONLY 分支；保留原 MIX 分支作为回退。
4. 删除或改写 AIV 相关同步、队列初始化与交接标志，补齐输出与 workspace 的初始化责任。
5. 在小、中、大 shape 上分别比较两种任务类型；确认平台下移且大 shape 不退化。
6. 用逐字节输出比较覆盖尾块、空任务和多核边界。

## 6. LLM 前置问题

kernel 内是否还有真实 AIV 工作？任务类型能否由目标 SDK 显式选择？AIV 侧同步与初始化由谁接手？小 shape 平台是否确由启动地板造成，而不是搬运或标量参数装载？

## 7. 验收标准

小 shape 的 kernel 时间平台下移，固定开销占比下降；大 shape 不退化。输出逐字节一致，尾块、空任务与多核边界通过。若平台未移动或大 shape 退化，回退原任务类型并重新定位固定开销来源。

## 检索卡（短卡）

动作：符合条件时将 MIX 启动改为 SDK 支持的纯 AIC 任务类型。
适用：原任务图只有 Cube 计算、没有 AIV 消费或跨核通知依赖的 Kernel。
限制：保留供数、初始化和输出归属；有必需 AIV 工作时走原路径，纯 AIC 仍需核间同步时使用支持该协议的 MIX 核型。
范围：MatMul 的任务类型选择及启动固定开销。
检索词：aic_only_launch_floor、core_count_derivation、core_underutilization、fixed_per_operation_cost、effective_core_count、fixed_cost_share、kernel_duration。
机会：形状扫描出现近水平耗时区间，并通过对照确认与 MIX 额外开销相关。
代价：需维护回退路径并重验资源初始化和同步；大形状可能无收益。
