---
type: Optimization
title: "屏障收窄到真实生产消费流水"
description: "仅把宽屏障改为覆盖真实依赖的流水同步；保留同步点数量，不同时删除冗余屏障。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.implementation.synchronization]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/barrier_scope_narrowing/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：屏障收窄到真实生产消费流水

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/barrier_scope_narrowing.md#L18)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅把宽屏障改为覆盖真实依赖的流水同步；保留同步点数量，不同时删除冗余屏障。

本次只评估该主干预的直接作用；布局、容量、尾块、所有权与必需同步的联动是正确性义务，不另计独立收益。独立的其他独立优化不得默认同时启用，也不继承原组合的历史收益。

## 2. 性能问题模式

本策略对应的候选瓶颈模式：sync_overhead, dependency_stall。这些是来源覆盖的候选症状，不证明当前原因成立。先用当前采集产物定位本条主干预对应的源码结构；若症状来自其他独立原因，改选相应其他独立策略。

## 3. 正确性红线

- 原实现使用宽屏障，且目标源码能证明该同步点只承载一对生产与消费流水的依赖。
- 核对事件类型、写完成与读开始、槽位复用时序。遇到跨核依赖或多个流水共享依赖时，保留能够覆盖所有依赖的同步。
- 用关键路径上的等待周期和流水空泡判断是否值得试验，性能轨迹不能替代依赖证明。

## 4. 泛化条件

适用范围限于能证明等价顺序的核内流水依赖。同流水屏障按目标产品和流水的 PipeBarrier 契约选用；跨流水仍使用对应的 SetFlag/WaitFlag。参见[核内屏障合同](../../../apis/simd_api/basic_api/sync_control/intra_core_sync/pipe_barrier_isasi.md)。

## 5. 实施步骤

1. 展开同步封装，标出同步点前后的读写流水与重叠区间，逐迭代核对 RAW、WAR、WAW 以及最后读者完成后的复用。
2. 对同流水依赖选择合法的流水屏障，对不同流水选择目标 SDK 支持且方向匹配的成对事件。核对事件 ID 管理、尾块和空任务所有分支的配对，不改其他同步点。
3. 比较等待周期、流水空泡和完整核耗时。重复运行覆盖跨迭代覆写；证明不足、出现异常或收益不稳定时恢复原同步。

## 6. LLM 前置问题

哪些冲突访问由原同步覆盖？它们是否真由同一对流水承载？事件号如何分配，最后读者和下一轮写者如何排序？

## 7. 验收标准

固定输入、设备与工具链，隔离该主干预做基线对照；直接观测 `sync_wait_time, pipe_idle_time, kernel_duration`（对应瓶颈 `sync_overhead, dependency_stall`）及端到端耗时，并验证尾块、边界 shape 与数值精度无回归。

该策略来自机制文档先验，来源于源库实际算子优化案例整理，迁移到新算子时须按正文边界复核；若直接指标未改善或任一正确性/精度项不通过，应回退基线。源库硬件分类不等于本卡已验证的平台。

## 检索卡（短卡）

动作：收窄单个宽屏障的覆盖范围，保持同步点数量。
适用：能证明等价顺序的核内流水依赖。
限制：核对事件类型和缓冲复用；跨核及其他流水依赖仍需覆盖。
范围：同一同步点的流水依赖覆盖。
检索词：barrier_scope_narrowing、event_pipe_binding、sync_overhead、dependency_stall、sync_wait_time、pipe_idle_time、kernel_duration。
机会：宽屏障导致可测的等待周期或流水空泡。
代价：需要逐条验证可见性与覆写时序；依赖证明不足时保留宽屏障。
