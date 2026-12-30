---
type: Concept
title: Task 任务类型、资源管理与下发回收模型
description: "Runtime 以 TaskInfo 表示任务，按芯片和任务类型注册处理函数。以 Event 为例说明任务分配、SQE 构造、完成处理及发送与回收分离的条件。"
tags:
- task.design
- topic.architecture
- topic.implementation.resource_lifecycle
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/design/modules/task/task.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/task/task.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/task/task_res.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/pool/task_allocator.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/task/task_base.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream_david.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v100/capture_adapt_v100.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_submit/v200/task_david.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/task_manager.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/event/event_task_v100.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/task/task_res_da.hpp
  role: implementation
created_at: '2026-09-30T04:14:33Z'
updated_at: '2026-12-25T07:45:53Z'
platforms: ['950', a3, a2, 310b, 310p, '910']
---

# Task 任务类型、资源管理与下发回收模型

Runtime 通过 `TaskInfo` 描述待下发的任务。任务所属的 Stream、任务类型和设备能力会影响资源分配、SQE 构造和回收方式。

## 常见任务类型

以下按用途列举 [`tsTaskType_t`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/task/task_base.hpp#L114) 中的部分任务类型。

| 任务分类   | 代表类型                                                           | 说明                 |
| ---------- | ------------------------------------------------------------------ | -------------------- |
| 计算类     | `TS_TASK_TYPE_KERNEL_AICORE`/`_AICPU`/`_AIVEC`               | 算子核执行           |
| 内存类     | `TS_TASK_TYPE_MEMCPY`                                            | H2D/D2D/D2H 异步拷贝 |
| 事件同步类 | `TS_TASK_TYPE_EVENT_RECORD`/`_STREAM_WAIT_EVENT`/`_NOTIFY_*` | 流间/卡间同步        |
| 条件类     | `TS_TASK_TYPE_LABEL_*`/`_STREAM_SWITCH`/`_STREAM_ACTIVE`     | 标签控制与分支       |
| 管理类     | `TS_TASK_TYPE_MAINTENANCE`/`_MODEL_EXECUTE` 等                 | 资源维护与模型执行   |

## 任务资源的两层管理

- Device 通过 [`TaskFactory`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/task/task.hpp#L233) 管理任务分配。常规分配路径通过 [`TaskAllocator`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task.cc#L213) 申请任务 ID，控制流的任务另走控制资源路径。
- Stream 通过 [`TaskResManage`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/task/task_res.hpp#L30) 管理本流的任务资源，David 平台使用 [`TaskResManageDavid`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream_david.cc#L983)。普通非捕获路径中，未配置流级任务资源时使用 Device 的任务工厂。已配置时，[v100 实现](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v100/capture_adapt_v100.cc#L126)可使用传入的任务对象，[v200 实现](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_submit/v200/task_david.cc#L319)调用 `AllocTaskInfo`。

## 按芯片和任务类型注册处理函数

[`RegTaskFunc`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/task_manager.cc#L1112) 根据芯片类型选择函数表，再按任务类型登记 SQE 构造、完成处理、资源清理和错误信息输出等函数。

以 v100 的 [`EventTaskRegister`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/event/event_task_v100.cc#L221) 为例，Event 模块为记录、复位和等待分别构造 `TaskFuncSingle`，再[逐项注册](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/event/event_task_v100.cc#L266)。其中 `TS_TASK_TYPE_EVENT_RECORD` 使用 `ConstructSqeForEventRecordTask` 构造 SQE，使用 `DoCompleteSuccessForEventRecordTask` 处理成功完成，使用 `EventRecordTaskUnInit` 清理任务。

## 任务下发与回收

1. [`Stream::AllocTask`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc#L5211) 按任务组更新、自动拆分、捕获或普通路径分配任务。
2. 填写任务类型、Stream 和任务参数。走硬件 SQ 的任务由相应处理函数构造 SQE，提交到硬件执行。
3. 回收任务时，以 v200 的 [`TryToReclaimTask`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_submit/v200/task_david.cc#L337) 为例，启用[发送与回收分离](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc#L4833)时按需唤醒回收线程，未启用时调用 `TaskReclaimByStream`。

在 Stars 平台上，[`Stream::Synchronize`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc#L2338) 按以下条件等待任务完成。

- 未启用发送与回收分离，或流已绑定模型时，调用 `StarsWaitForTask`。
- 启用分离、流未绑定且同步尚未完成时，[`SynchronizeImpl`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc#L2297) 先等待任务执行完成。若有需要关注完成报告的任务，还要等待该任务回收。否则唤醒回收线程后返回。

## 适用条件与失效边界

- 发送与回收分离要求 Stars 平台支持回收线程，且流未绑定 DVPP 组、未启用 Software SQ，并排除 AICPU 和 CP_PROCESS_USE 流。
- 核对任务行为时，先确认芯片和任务类型对应的注册函数，再核对 Stream 的分配与同步分支。不同任务的 SQE 字段及完成处理可以不同。

## 相关知识

- [Stream SQ/CQ 异步执行与任务回收机制](stream_sqcq_async_mechanism.md)——任务组 SQE、下发与同步
- [Device 生命周期、资源池与回收线程](device_lifecycle_and_resources.md)——TaskFactory 归属与回收线程
- [Kernel 二进制加载与执行模型](kernel_program_loading_model.md)——计算类任务执行的内核来源
