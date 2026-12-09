---
type: Optimization
title: "GLU 双投影复用同一 A tile 以减少重复加载"
description: "GLU 的两个投影共享同一 K 窗口 A tile，分别保持 gate 和 act 的累加与交接。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/a5/dual_branch_mmad_glu_fusion/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：GLU 双投影复用同一 A tile 以减少重复加载

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/dual_branch_mmad_glu_fusion.md#L19)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅复用同一 K 窗口中的 A 供两路独立累加；保持原后处理和结果交接路径。

本次只评估该主干预的直接作用；布局、容量、尾块、所有权与必需同步的联动是正确性义务，不另计独立收益。独立的其他独立优化不得默认同时启用，也不继承原组合的历史收益。

## 2. 性能问题模式

同一 GLU 输出 tile 的 gate/act 投影重复加载完全相同的 A，且 A 搬运在关键供数路径。两个权重视图允许在同一 K 窗口独立发射；不要求同时改变 L0C→UB 交接或向量后处理。

## 3. 正确性红线

两路必须读取同一 A 地址、dtype、布局和真实有效 K；两路对应权重、Bias 和 Scale 的输出切片按逻辑映射匹配，不能互换 gate/act。保留已验证的激活和舍入。A 直到两路最后读取完成才允许覆盖，核算 L0C 累加器、B staging 与存活 A 的对齐峰值。K、N 尾与空组按有效范围进行，padding 不作为贡献。SplitK/StreamK 按原协议形成两路 final C 后再送 GLU。

## 4. 泛化条件

两路确实读取同一 A，重复装载拖慢供数。

## 5. 实施步骤

盘点两投影共享的输入 tile、各自权重和累加器，先核算同时存活容量，再组织共享输入加载。

## 6. LLM 前置问题

何时释放共同输入和两路累加器？gate 和 value 的配对能否跨尾块保持？

## 7. 验收标准

固定 K 切法、后处理和结果交接，只改 A 槽复用。测每 K 窗口 A 搬运次数/字节、MTE 等待和总耗时，同时验证两路中间值与最终输出，覆盖尾组、无 Bias 路径和不同权重排布。容量、可见性或精度不满足，或 A 流量下降但耗时无稳定改善时，恢复独立装载。

## 检索卡（短卡）

动作：一个 K 窗口的 A tile 由 gate 和 act 两路共享，各自独立累加。
适用：两路确实读取同一 A，重复装载拖慢供数。
限制：A 最后读者完成才回收；分别核对权重切片、尾块、累加器和 final C。
范围：GLU 双投影的 A 供数。
检索词：dual_branch_mmad_glu_fusion、GLU、A tile、双 MMAD、MTE。
机会：重复 A 装载是可测的供数等待来源。
代价：延长 A 槽寿命并同时占用两路累加与暂存。
