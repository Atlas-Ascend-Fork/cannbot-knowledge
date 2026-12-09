---
type: Optimization
title: "输出消费延后一拍以填充结果等待"
description: "保持生产与计算发射规则，输出槽允许时延后一轮消费并验证收束。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.tiling, topic.implementation.synchronization, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/pipeline_output_consume_one_round_later/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：输出消费延后一拍以填充结果等待

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/stage_issue_order_reschedule.md#L14)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅在槽与依赖允许时延后一拍消费输出；保持原搬运/计算发射相对顺序。

本次只评估该主干预的直接作用；布局、容量、尾块、所有权与必需同步的联动是正确性义务，不另计独立收益。独立的其他独立优化不得默认同时启用，也不继承原组合的历史收益。

## 2. 性能问题模式

现有流水在当前轮等待输出就绪而留下空泡；下一轮有可提前的独立工作。先确定生产供数及计算的相对发射顺序可以保持，并且消费者允许延后。

## 3. 正确性红线

每个任务和代际映射到实际物理槽。生产写好后发布；读取完成才释放，不能仅凭观察到双缓冲就推定下一生产安全。首轮没有前序结果时不读，最后一轮显式排空，空轮和尾轮配对不能漏。延后前核对反向信用和其他消费者，避免双方互等。

## 4. 泛化条件

适用范围以相邻分块交错的 Fixpipe 后处理路径为例。逐槽证明前一轮输出何时就绪、读取和归还，首尾只处理实际下发的轮次。参见[相邻输出阶段交错实现](../../../operators/aclnn/transformer/gmm/grouped_matmul_finalize_routing_950.md)。

## 5. 实施步骤

按轮次标明发布、读取与回收，只把消费移到下一轮，补首轮不读和末轮排空。

## 6. LLM 前置问题

延迟一轮会延长几个槽的存活？反向信用是否会阻塞下一轮生产？

## 7. 验收标准

仅移动输出消费时点，记录空泡、重叠和总时长。压力测试多轮和交替空尾，验证不存在读旧结果、覆盖、遗漏或死锁。若实际存活超过槽数、依赖不闭合或性能无增益则恢复原消费时点。

## 检索卡（短卡）

动作：把输出消费移到下一轮，保留生产者发射顺序。
适用：存在可先做的独立工作且当前等待暴露在关键路径。
限制：槽覆盖最大在途、首轮无前序、尾轮排空与代际匹配。
范围：输出消费时点。
检索词：pipeline_output_consume_one_round_later、输出缓冲、尾轮排空、流水空泡。
机会：缩小暴露的结果等待。
代价：延长槽寿命，可能增加反向背压。
