---
type: Optimization
title: "Cube 结果直达向量可见片上空间"
description: "在目标接口与归约合同允许时，把 Cube 中间结果交接到向量可读片上槽。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.programming_model.execution_unit.vector, topic.tiling, topic.implementation.synchronization]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/a5/l0c_vector_direct_handoff/strategy.md
  role: supporting
created_at: "2026-12-02T06:22:00Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：Cube 结果直达向量可见片上空间

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/l0c_vector_direct_handoff.md#L36)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅替换原中间结果交接存储路径与必要同步；不同时融合反量化或后处理算术。

本次只评估该主干预的直接作用；布局、容量、尾块、所有权与必需同步的联动是正确性义务，不另计独立收益。独立的其他独立优化不得默认同时启用，也不继承原组合的历史收益。

## 2. 性能问题模式

基线经 GM 存取 Cube 中间量，后续消费者仅需要该量的合法向量视图，且中转位于关键路径。目标 SDK 必须提供所需直达格式和生产、消费两端的事件语义；下游还需 GM 表示时保留基线。

## 3. 正确性红线

保持原累加分段、写出 dtype 和转换/舍入语义，不能因省存回而跳过原表示边界或提前消费未完整的 Split K。检查有效 M/N、格式转换后的 UB pitch、空任务及尾块。按对齐后实际双缓冲和在途槽核算容量。生产发布需在写完成后，消费在取得可见性后，槽在所有消费者读完后方可复用。

## 4. 泛化条件

原 GM 中转位于关键路径，且目标支持直达格式。

## 5. 实施步骤

先核对目标 Fixpipe 与 L0C→UB 的类型、布局及可见性，再替换 GM 中转并保留独立后处理。

## 6. LLM 前置问题

向量消费者何时可读？部分和与最终输出能否沿同一路径区分？

## 7. 验收标准

固定算术与反量化、后处理、分核，只换中间交接路径。核对原/新中间表示与输出，运行长 K、相消、尾形状和多轮复用的对照；测 GM 中间流量、交接等待、UB 占用和端到端时间。原接口或精度/占用无法满足、或收益不稳定时恢复 GM 路径。

## 检索卡（短卡）

动作：将 Cube 中间结果写入目标向量可读取的片上槽。
适用：原 GM 中转位于关键路径，且目标支持直达格式。
限制：保持原分段、表示和归约顺序，明确发布、读取与槽回收。
范围：中间结果交接，不改反量化及后处理。
检索词：l0c_vector_direct_handoff、L0C2UB、GM 中转、交接等待。
机会：可减少重复 GM 读写。
代价：新增 UB 在途占用和事件等待，可能抵消流量收益。
