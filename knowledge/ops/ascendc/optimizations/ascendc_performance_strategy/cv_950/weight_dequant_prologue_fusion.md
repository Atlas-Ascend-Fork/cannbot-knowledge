---
type: Optimization
title: "低比特权重反量化 Prologue 与 MMAD 的 V+C 融合"
description: "低比特权重参与 MMAD 前需反量化；独立 kernel 先写整份反量化权重再读回，会产生全量高精度往返、workspace 与额外 launch。把反量化放进 Prologue：AIV 按 MMAD 即将消费的 K/N 窗口读取低比特 B 与 perchannel scale/offset，反量化后写 L1，AIC 从 L1 直接读取做 MMAD。边界是仅覆盖 AIV→AIC 的 V+C 方向与 perchannel 参数，原生 A8W8/MX 路径应走 native；L1 窗口所有权、V+C 同步与 final drain 必须闭合，Epilogue 为 void。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.implementation.synchronization, topic.precision, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/a5/weight_dequant_prologue_fusion/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：低比特权重反量化 Prologue 与 MMAD 的 V+C 融合

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/weight_dequant_prologue_fusion.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

低比特量化权重 `B[q,k,n]`（如 int8）参与矩阵乘前需要反量化成 bf16/fp16。朴素做法是先用一个独立 kernel 把整个权重反量化到全局内存，再启动 MMAD 从 GM 读取；这会产生一次全量写 + 全量读、一块与反量化权重同量级的 workspace，以及一个额外 kernel。

改造是把反量化放进 MMAD 的 Prologue，形成 V+C 融合：AIV 按 MMAD 即将消费的 K/N 窗口，从 GM 读取低比特 B 与 perchannel 的 `scale[n]/offset[n]`，反量化后写入 L1；AIC 从 L1 直接读取 `B_dequant` 执行 MMAD。数据在片上交接，反量化只对当前窗口做一次，workspace 与独立 kernel 消失。

反事实：独立反量化 kernel 时，权重被完整写读一次；Prologue 融合后，同一窗口在 L1 内完成转换，全局流量从「低比特读 + 高精度写 + 高精度读」降为「低比特读」。

边界：本条只覆盖「AIV 先反量化、AIC 后 MMAD」的 V+C 方向，perchannel 参数，且 Blaze 原生量化路径（A8W8/MX scale）不适用——原生支持的走 native，不进入 custom 场景。反量化与 MMAD 之间存在生产者/消费者同步，L1 窗口的所有权、复用和释放必须闭合。Epilogue 固定为 void；若还需要向量后处理，那是另一条 C+V 场景，数据流方向相反，不能同时命中。

## 2. 性能问题模式

- 时间线上 MMAD 之前有一段独立的权重反量化 kernel，耗时与权重规模成正比。
- 反量化结果写入全局内存后又被 MMAD 读回，端到端有两次高精度流量。
- workspace 中驻留一份与反量化权重同量级的数据。
- 权重每次调用都反量化，缓存难以复用。

反向判据：权重已经是 MMAD 可直接消费的格式，或反量化成本可忽略，或属于原生 A8W8/MX 路径，则本条不适用。

## 3. 正确性红线

- 反量化公式、scale/offset 的广播轴（perchannel 沿 n）与舍入模式必须由 Golden 冻结；`scale[n]`/`offset[n]` 不能错位到 k。
- AIV 写入 L1 的窗口必须与 AIC 即将消费的窗口一一对应；生产者/消费者同步（含 final drain）必须闭合，不能靠时间顺序。
- L1 窗口的复用不能在 AIC 读完前被下一窗口覆盖；双缓冲时两个槽的所有权必须可证明。
- Cast 的 dtype 组合、CastTrait、Load/StoreDist 必须按目标 SDK 的受支持表核对；未支持的组合不能假定可用。
- K/N tail 必须按真实逻辑长度反量化；窗口之外的数据不能进入 MMAD。
- 反量化参数的 dtype 与输出 dtype 一致；中间精度不因融合而降低。
- 该场景 Epilogue 为 void；不得在同一路线里偷偷追加后处理。

## 4. 泛化条件

适用：

- 低比特量化权重需要在 device 侧反量化后参与 MMAD。
- 反量化参数为 perchannel，且 shape/layout/transpose 可冻结。
- Blaze 原生量化路径无入口，需要 `blaze_custom` 的 V+C Prologue。
- L1 能容纳反量化窗口与 staging。

不适用 / 需退回：

- A8W8/MX 等原生量化路径已支持，应走 native。
- pergroup/更复杂量化，当前合同未覆盖。
- 还需要 C+V Epilogue 后处理（方向相反，另立场景）。
- L1 容量不足或同步协议无法闭合。

与 [dual_branch_mmad_glu_fusion](dual_branch_mmad_glu_fusion.md) 的分流：后者在 MMAD 内做双分支并在其后组合；本条在 MMAD 前做权重反量化。与 [elementwise_broadcast_epilogue_fusion（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/a5/elementwise_broadcast_epilogue_fusion/strategy.md) 的分流：后者是 AIC→AIV 的后融合；本条是 AIV→AIC 的前融合。与 [cross_call_prepack_cache](cross_call_prepack_cache.md) 的分流：后者跨调用缓存预打包结果；本条在每次调用的片上窗口内完成反量化，不产生持久副本。

## 5. 实施步骤

1. 冻结反量化公式、perchannel 广播轴、dtype 与舍入。
2. 确定 MMAD 的 K/N 窗口与 L1 布局，设计 AIV 写入、AIC 读取的地址合同。
3. 实现 V+C 同步：窗口就绪、消费完成、槽复用与 final drain。
4. 核对 Cast 组合与 trait，处理 K/N tail 与窗口外数据。
5. 在单窗口、多窗口、双缓冲复用、tail 和不同 dtype 上验证。
6. 比较反量化 kernel 是否消失、全局流量、L1 峰值与端到端。

## 6. LLM 前置问题

量化是 perchannel 还是 pergroup？反量化参数的广播轴与公式是什么？MMAD 的 K/N 窗口如何划分、L1 如何布局？V+C 同步与槽复用如何证明？目标 SDK 支持哪些 Cast 组合？是否已有原生量化路径可用？

## 7. 验收标准

独立反量化 kernel 与高精度全局往返消失；MMAD 输入逐字节或按精度合同一致；同步无竞态，窗口复用与 tail 全部覆盖。若 L1 容量或 Cast 能力不满足，回退独立反量化并记录边界。

## 检索卡（短卡）

动作：低比特权重反量化 Prologue 与 MMAD 的 V+C 融合。
适用：低比特量化权重需要在 device 侧反量化后参与 MMAD。
限制：反量化公式、scale/offset 的广播轴（perchannel 沿 n）与舍入模式必须由 Golden 冻结；`scale[n]`/`offset[n]` 不能错位到 k。
范围：低比特 MatMul 权重供数、向量反量化与 MMAD 交接。
检索词：weight_dequant_prologue_fusion、dequant_placement、intermediate_traffic、workspace_pressure、precision_conversion_overhead、dram_traffic、workspace_peak、kernel_duration。
机会：时间线上 MMAD 之前有一段独立的权重反量化 kernel，耗时与权重规模成正比。
代价：AIV 写入 L1 的窗口必须与 AIC 即将消费的窗口一一对应；生产者/消费者同步（含 final drain）必须闭合，不能靠时间顺序。
