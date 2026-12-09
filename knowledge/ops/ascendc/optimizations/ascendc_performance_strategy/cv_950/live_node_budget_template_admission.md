---
type: Optimization
title: "用存活缓冲峰值评估模板准入"
description: "按真实带对齐的存活缓冲字节筛选特化模板，分别验证容量变化与派发收益。"
tags: [task.optimization, topic.implementation.pipeline, topic.implementation.synchronization]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/live_node_budget_template_admission/strategy.md
  role: supporting
created_at: "2026-12-02T06:22:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：用存活缓冲峰值评估模板准入

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/live_node_budget_template_admission.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

按有效峰值容量重算特化模板准入。

## 2. 性能问题模式

确认某些形状仅因预算条件被拒绝进入特化模板，再检查是否能用已经证明合法的缓冲方案降低峰值。容量按生命周期内最大真实分配求和，计对齐、保留空间、双缓冲和临时区。只有当前分配器明确等大小切槽时才可均分预算。缓冲数减少并不必然减少峰值字节。

## 3. 正确性红线

最后一个异步消费者结束才释放缓冲，检查视图别名、跨轮悬挂引用、空任务与尾形状。保持模板原布局、粒度、掩码和容量条件。删除广播、下沉操作、复用源存储等候选各自证明并单独计收益；输入尺寸为一不足以证明可删除其广播语义。

## 4. 泛化条件

源码证实容量条件限制特化模板命中。

## 5. 实施步骤

按执行顺序画出每个活跃对象的创建和最后读取，计入对齐及双缓冲后做模板准入。

## 6. LLM 前置问题

容量受单个 tile 限制，还是同时存活的节点集合限制？

## 7. 验收标准

列出 baseline 与候选在每阶段的峰值、各模板准入谓词及真实选路。对照仅节省容量与放宽选路的效果，核对命中新区间和边界外原路径。报告实际峰值、命中模板和端到端耗时；若不能证明容量、安全复用或真机收益，保留原派发。

## 检索卡（短卡）

动作：按有效峰值容量重算特化模板准入。
适用：源码证实容量条件限制特化模板命中。
限制：按实际 dtype、对齐、保留区及最后读者求峰值；保持其他准入条件。
范围：存活缓冲预算和模板派发。
检索词：live_node_budget_template_admission、存活区间、模板准入、峰值容量。
机会：合法复用腾出的存储可扩大实际命中范围。
代价：延迟释放或多出的同步可能抵消派发收益。
