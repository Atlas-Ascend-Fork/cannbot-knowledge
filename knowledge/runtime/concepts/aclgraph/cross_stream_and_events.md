---
type: Concept
title: ACL Graph 跨流捕获与 Event 同步
description: "ACL Graph 通过 Event 建立跨流捕获依赖。显式添加的流和执行流在图执行前后通过 Event 双向同步，图结束通知另用 Notify。"
tags:
- task.design
- topic.graph_execution
- topic.implementation.synchronization
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/design/features/aclgraph.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/model/capture_model.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model_utils.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v100/api_impl_capture_event.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_session.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/event/event_software.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/15_model_running_instance_management.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/07_event_management.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_standard_soc.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/event/event.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v200/api_impl_david_capture_event.cc
  role: implementation
created_at: '2026-10-17T03:45:23Z'
updated_at: '2026-12-25T07:44:03Z'
platforms: ['950', a3, a2]
---

# ACL Graph 跨流捕获与 Event 同步

捕获期间，Event 把多条 Stream 的任务关联到同一张图。执行图时，显式添加的 Stream 与执行流之间还需要建立执行前后的依赖。

## 通过 Event 建立跨流依赖

1. 在主流上调用 `aclmdlRICaptureBegin`，然后用 `aclrtRecordEvent` 记录 Event。
2. 其他 Stream 通过 `aclrtStreamWaitEvent` 等待该 Event，直接或间接加入同一捕获模型。记录和等待不能属于不同的捕获模型。参见[捕获流关联](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model_utils.cc#L249)和[跨模型检查](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v100/api_impl_capture_event.cc#L88)。
3. 子流完成待捕获的任务后，再记录 Event，让依赖链回到主流。在主流上调用 `aclmdlRICaptureEnd` 时，若子流没有按要求汇合，捕获会失败。参见[汇合检查](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_session.cc#L818)。

## 捕获期的 Event

以 v100 路径为例，Runtime 将[捕获事件](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v100/api_impl_capture_event.cc#L78)登记到 `CaptureModel::captureEvents_`，结束捕获时调用 [`ResetCaptureEvents`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_session.cc#L998) 复位。软件 Event 的记录与等待分别由 [`RecordSoftwareEvent`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/event/event_software.cc#L63) 和 [`CaptureWaitProcess`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/event/event_software.cc#L109) 等方法处理。

图与外部 Stream 或其他图同步时，可使用 `aclrtCreateEventExWithFlag` 创建带 `ACL_EVENT_SYNC` 的 Event，再通过 `aclrtRecordEventWithFlag` 或 `aclrtStreamWaitEventWithFlag` 指定外部操作。旧标志 `ACL_EVENT_EXTERNAL` 自 CANN 9.3.0 起废弃，取值组合、子图限制及等待超时要求见 [Event 同步机制](../event_synchronization_model.md)。

## 执行流与显式添加流的同步

通过 `rtStreamAddToModel` [显式添加的流](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L1318)记录在 `addStreamMap_` 中。图执行时，Runtime 使用 `streamSyncEvent_` 建立以下依赖。没有显式添加流时跳过这两步。

| 时机 | 记录 Event 的流 | 等待 Event 的流 | 作用 |
| --- | --- | --- | --- |
| [执行前](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L381) | 添加流 | 执行流 | 图执行前等待添加流上此前的任务完成 |
| [执行后](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L401) | 执行流 | 添加流 | 添加流的后续任务等待图执行完成 |

[图结束 Notify](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L1208)用于图结束通知。排查显式添加流与执行流的先后关系时，应核对 `SetEventBeforeExecute` 和 `SetEventAfterExecute` 两处的记录、等待方向。

## 适用条件与失效边界

- 通过 Event 依赖加入捕获的流与显式添加的流，适用的汇合检查不同。`CheckCaptureModelValidity` 在检查末级子流时跳过显式添加的流。
- 捕获事件的下发路径随设备能力而异。验证时先确认流加入模型的方式，再检查捕获结束时的依赖和执行前后的 Event 操作。

## 相关知识

- [ACL Graph 捕获-执行分离模型与整体架构](overview.md)——AddStream 与多流图总览
- [Event 跨流与跨进程同步机制](../event_synchronization_model.md)——Event 作为运行期同步原语
- [单流捕获与级联流机制](stream_capture_mechanism.md)——单流到多流的扩展
