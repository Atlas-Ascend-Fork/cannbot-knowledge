---
type: Concept
title: Event 跨流与跨进程同步机制
description: CANN Runtime Event（继承 NoCopy）在 Stream 记录位置、其他 Stream 经 StreamWaitEvent 等待实现跨流同步；支持 Host 阻塞 Synchronize、状态查询、计时（ElapsedTime）与 IPC 跨进程同步；Event Flag（SYNC/TIME_LINE/IPC 等）决定创建分支与同步行为。
tags:
- task.design
- topic.architecture
- topic.implementation.synchronization
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/design/modules/event/event.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/event/event.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/07_event_management.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/event.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/event/event.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/event/ipc_event_starsV2.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc
  role: implementation
created_at: '2026-09-30T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms: ['950', a3, a2]
---

# Event 跨流与跨进程同步机制

本卡蒸馏 Runtime 核心层 Event 的同步语义与形态，供理解跨 Stream 依赖、Host 等待、计时与 IPC 同步时参考。

## 核心同步模型

`Event`（[`event.hpp`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/event/event.hpp#L59)，继承 `NoCopy`）用于**流间任务同步**：在一个 Stream 的任务序列中记录一个"位置"，另一个 Stream 等待该位置到达，从而建立跨 Stream 依赖。四个核心方法：

- [`Record(stm)`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/event/event.hpp#L73)：在 `stm` 当前位置记录事件（`aclrtRecordEvent`）。
- [`Wait(stm, timeout)`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/event/event.hpp#L74)：让 `stm` 等待事件完成（`aclrtStreamWaitEvent`），实现跨流同步。
- [`Query()`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/event/event.hpp#L76)：查询事件记录状态（`aclrtQueryEventStatus`），非阻塞。
- [`Synchronize(timeout)`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/event/event.hpp#L79)：**Host 侧阻塞**等待事件完成（`aclrtSynchronizeEvent`），确保该事件之前的 Stream 任务全部执行完毕。

与 [Stream 同步](stream_sqcq_async_mechanism.md)（等待整条流完成）不同，Event 允许**部分同步**（只等到记录点）与**跨流/跨进程**依赖。

## Event Flag 决定形态与行为

Event 经 `aclrtCreateEventWithFlag`/`aclrtCreateEventExWithFlag` 传入 Flag，两种创建接口支持的 Flag 和组合各有约束：

| Flag | 值 | 用途 |
| --- | --- | --- |
| `ACL_EVENT_SYNC` | 0x01 | 用于多 Stream 间同步 |
| `ACL_EVENT_CAPTURE_STREAM_PROGRESS` | 0x02 | 跟踪 Stream 的任务执行进度 |
| `ACL_EVENT_TIME_LINE` | 0x08 | 时间线事件，用于计时 |
| `ACL_EVENT_DEVICE_USE_ONLY` | 0x10 | 仅设备内部使用 |
| `ACL_EVENT_EXTERNAL` | 0x20 | 用于图捕获时的任务更新，CANN 9.3.0 起废弃 |
| `ACL_EVENT_IPC` | 0x40 | 由 `aclrtCreateEventExWithFlag` 单独指定，用于进程间同步，不支持图捕获 |

在 Ascend 950、Atlas A3 和 Atlas A2 上，图捕获中的外部 Event 使用 `aclrtCreateEventExWithFlag` 创建，标志须为 `ACL_EVENT_SYNC` 或 `ACL_EVENT_SYNC | ACL_EVENT_TIME_LINE`。后一种组合用于外部记录时，还要求 TS 固件支持 `TS_FEATURE_SQ_DYNAMIC_ENABLE_CQE`。

- 在捕获中的 Stream 上，`aclrtRecordEventWithFlag` 指定 `ACL_EVENT_RECORD_EXTERNAL`，或 `aclrtStreamWaitEventWithFlag` 指定 `ACL_EVENT_WAIT_EXTERNAL`。外部等待的 `timeout` 只能为 `0`。
- 同一张图捕获期间，同一 Event 只能下发一次外部记录或外部等待，二者不能同时下发。子图不支持这两种外部操作。
- 同一 Event 的 Record 和 Wait 各自不能在默认和外部标志之间切换。

## 典型用法

- **跨流同步**：`aclrtRecordEvent(event, stream1)` + `aclrtStreamWaitEvent(stream2, event)`——stream2 等待 stream1 的记录点。
- **计时**：两个 `ACL_EVENT_TIME_LINE` 事件分别 Record 起止点，`Synchronize` 后 `aclrtEventElapsedTime` 得到毫秒间隔。计时前必须同步等待两个 Event 完成。
- **IPC 跨进程**：进程 A 创建 IPC Event，调用 `aclrtIpcGetEventHandle` 导出句柄，再调用 `aclrtRecordEvent`。进程 B 通过 `aclrtIpcOpenEventHandle` 打开句柄，调用 `aclrtStreamWaitEvent` 等待。使用完后两端分别销毁各自的 Event。

## 状态枚举

- `aclrtEventRecordedStatus`：`NOT_READY(0)` / `COMPLETE(1)`（记录是否完成）。
- `aclrtEventWaitStatus`：`COMPLETE(0)` / `NOT_READY(1)` / `RESERVED(0xFFFF)`（等待状态）。

## 适用条件与失效边界

- 适用：理解 Event 的记录/等待/查询/阻塞四种语义、Flag 对形态的影响，以及跨流/计时/IPC 三类场景。
- 失效边界：Flag 的数值与可用组合、DavidEvent/IpcEvent 的下发路径随平台（Stars/David）与版本不同；计时精度与 IPC 能力依赖硬件与驱动支持。具体组合以相应创建接口的说明为准。
- 验证方式：以 `event/event.hpp` 的类与方法为准；Flag/状态枚举核对 acl 头文件；设计文档 `docs/zh/design/modules/event/event.md` 作导读。

## 相关知识

- [Stream SQ/CQ 异步执行与任务回收机制](stream_sqcq_async_mechanism.md)——Event 记录/等待在 Stream 任务序列中的位置
- [Runtime 分层架构与进程/对象模型](layered_architecture.md)——Event 与 Device/Context 的关联
- [Event 管理 API](../apis/event_management/index.md)——Event 创建、记录、查询、同步与跨进程接口
