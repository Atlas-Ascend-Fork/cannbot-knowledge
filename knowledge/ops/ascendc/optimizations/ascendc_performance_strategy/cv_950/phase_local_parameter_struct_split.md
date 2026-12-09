---
type: Optimization
title: "按使用阶段拆分大参数结构以减少标量访存压力"
description: "从稳定的下发结构解析阶段专用参数视图，减少实际重复读取并保持字段语义。"
tags: [task.optimization, topic.implementation.pipeline, topic.implementation.synchronization, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/phase_local_parameter_struct_split/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：按使用阶段拆分大参数结构以减少标量访存压力

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/scalar_loadstore_spill_elimination.md#L46)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅按阶段拆分参数结构并更新传递；不照搬 cacheline 大小或容量阈值。

本次只评估该主干预的直接作用；布局、容量、尾块、所有权与必需同步的联动是正确性义务，不另计独立收益。独立的其他独立优化不得默认同时启用，也不继承原组合的历史收益。

## 2. 性能问题模式

确认长生命周期参数结构造成热点阶段重复装载、过大存活集合或 spill，先排除插桩造成的标量上升。已有编译器已消除同一装载时保留原结构。

## 3. 正确性红线

依阶段列出只读字段、可写状态和共享字段；不得将调用方需要的写回丢入局部副本。默认保持 Host 下发 ABI，设备端用合法的局部视图或局部值。若同一动作确需变更传输布局，须按版本同时审计 Host 打包、字段大小、字节序、对齐、Device 解析和旧 ABI 入口。

## 4. 泛化条件

大参数对象在热点重复读或引发 spill。

## 5. 实施步骤

按阶段划分只读、共享和可写字段，优先尝试设备侧局部视图，保持 Host 下发合同。

## 6. LLM 前置问题

哪些字段必须原地写回，哪些可以按值复制？拆分是否新增装配开销？

## 7. 验收标准

固定缓冲分配、展开度和参数编码，仅拆阶段使用视图。覆盖动态分支、变长尾块和写回路径，检查字段值与原执行。测标量加载、spill、对象复制成本与实际时延；收益不稳定或 ABI 无法验证时恢复原视图。

## 检索卡（短卡）

动作：把阶段所需字段形成生命周期更短的参数视图。
适用：大参数对象在热点重复读或引发 spill。
限制：共享状态和写回保留；任何下发 ABI 变化都须兼容验证。
范围：阶段参数视图，固定编码和缓冲分配。
检索词：phase_local_parameter_struct_split、标量访存、参数视图、ABI。
机会：减少阶段无关字段的装载或寄存器占用。
代价：额外复制和版本维护可能抵消节省。
