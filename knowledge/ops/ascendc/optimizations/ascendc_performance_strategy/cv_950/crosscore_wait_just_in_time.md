---
type: Optimization
title: "跨核等待后移到真实首次消费点"
description: "定位跨核就绪等待与首次消费之间的独立工作，将等待移到首次相关访问前，保持原通知与槽复用合同。"
tags: [task.optimization, topic.implementation.pipeline, topic.implementation.synchronization, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/crosscore_wait_just_in_time/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：跨核等待后移到真实首次消费点

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/crosscore_sync_loop_depth_placement.md#L45)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

生产核通过槽交付数据，消费核在轮首先等就绪。若轮首还有独立的地址计算、局部参数准备或与该槽无关的搬运，过早的等待会把这些动作推迟。先从时间线确定等待造成的空档，再按源码和实际流水找出能放到等待前的工作。

本卡只移动消费侧的等待。通知频率、flagId、参与者、计数、槽深与签收协议沿用基线。

## 2. 性能问题模式

轮首等待形成可见空档，等待后的地址计算、参数准备或独立搬运可能提前。按源码下发顺序和执行流水确认其独立性。

## 3. 正确性红线

- 发布侧保证对应数据已经完成，消费侧等待覆盖所有消费分支的首次依赖操作及其实际流水；对 GM 或片上直达等不同载体，保留各自的可见性合同。
- 等待的源码位置、阻塞的流水、指令实际下发的次序须同时核对。具体原语可参见 [CrossCoreWaitFlag](../../../apis/simd_api/basic_api/sync_control/inter_core_sync/cross_core_wait_flag_isasi.md) 的产品约束；其他原语按实际合同核对。
- 保持原通知和消费次数。即使预备工作延长，也要满足该 flagId 的在飞容量，避免旧通知未消费就越代。读完后才释放对应槽位。

## 4. 泛化条件

适用范围限于使用目标产品支持的 CrossCoreWaitFlag 模式且交接流水可明确确认的路径。只提前独立准备，保持原协议的发布、首次依赖和槽归还。参见[等待支持范围](../../../apis/simd_api/basic_api/sync_control/inter_core_sync/cross_core_wait_flag_isasi.md)。

- 平台差异注意：Atlas A3/A2 上 `CrossCoreWaitFlag` 的 `pipe` 参数不生效、会阻塞全部流水，等待之后其他流水的独立工作也会被挡住，A3 上的掩盖收益需单独实测评估。


## 5. 实施步骤

1. 按任务轮次列出生产完成、就绪发布、各消费流水的首次依赖操作、最后一次读取完成、槽回收。首次依赖包含读、写、复用和已下发但尚未执行的搬运。
2. 找出旧等待与最早依赖操作之间可独立执行的指令。核对它们所使用的队列、状态及槽均已可用，且推进后不会增加环形等待。
3. 仅前移独立工作。把相同的等待放在最早依赖指令被下发前，并确认它确实约束该指令所属流水。
4. 保持消费者读完才释放槽。逐轮核对空任务、尾轮、重新进入和槽复用的通知次数、flagId 与代际。

### 一轮交接示意

```text
生产侧    写槽 s 完成 → 发布 ready(s,r) → 等槽可覆写
消费原序  等 ready(s,r) → 准备独立元数据 → 读取槽 s → 归还槽 s
消费调整  准备独立元数据 → 等 ready(s,r) → 读取槽 s → 归还槽 s
```

如果元数据准备会读取槽头、等待该轮状态，或者它发出的异步搬运先碰到槽，那条操作就是首次依赖，等待必须留在它前面。

## 6. LLM 前置问题

当前轮最早访问哪块槽，最早下发在哪条指令？发布和首次消费分别在哪条流水？同一 flagId 容许几轮在飞？空任务与尾轮如何配对和归还？

## 7. 验收标准

固定输入、分核、槽深和通知协议，只改等待位置。用生产者较慢、零任务、两轮复用和非整除尾轮检查输出、事件配对、可见性和无挂起。再对照最早依赖指令、消费者空档、重叠区间和端到端耗时。若提前阶段会触碰槽或引入额外依赖，或收益不超过测量噪声，恢复原等待位置。

有 Cube→Vector 槽式交接时，可对照[原有交接流水](cv_handoff_pipeline.md)中的生产完成与消费归还边界。此卡的示意用于构造验证，收益须按目标实现实测。

## 检索卡（短卡）

动作：将同一跨核等待后移到首次依赖操作之前。
适用：使用目标产品支持的 CrossCoreWaitFlag 模式且交接流水可明确确认的路径。
限制：等待覆盖所有分支首次依赖的实际流水，保留代际配对、可见性和槽归还。
范围：消费者等待位置。
检索词：crosscore_wait_just_in_time、跨核等待、首次消费、流水空泡。
机会：提前做独立工作后可减少等待造成的空泡。
代价：跨分支与循环需逐项重验依赖和反向流控。
