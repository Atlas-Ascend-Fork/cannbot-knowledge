---
type: Concept
title: Device 生命周期、资源池与回收线程
description: CANN Runtime Device 的初始化与释放、Device 与 Primary Context 的引用计数、资源池复用及任务回收线程的唤醒条件。
tags:
- task.design
- topic.architecture
- topic.implementation.resource_lifecycle
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/design/modules/device/device.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/device/device.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/device/raw_device.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/runtime.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/04_device_management.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/runtime.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/device/raw_device.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_device.cc
  role: implementation
created_at: '2026-09-30T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms: ['950', a3, a2, 310b, 310p, '910']
---

# Device 生命周期、资源池与回收线程

本卡蒸馏 Runtime 核心层 Device 的生命周期、资源组成与回收机制，供理解 `aclrtSetDevice`/`aclrtResetDevice` 背后发生了什么、以及 Device 为何能跨 Stream 共享资源时参考。

## 三层继承与接口

Device 对外是抽象接口，经三层继承实现（详见 [Runtime 分层架构](layered_architecture.md)）：[`Device`（接口，`NoCopy`）](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/device/device.hpp#L182) → `GroupDevice`（设备组）→ [`RawDevice`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/device/raw_device.hpp#L31)（实际设备）。`Device` 把核心操作声明为纯虚函数，由 `RawDevice` 实现。

## 生命周期：Init → Start → Stop

`aclrtSetDevice` → `Runtime::DeviceRetain(devId, tsId)` 在首次获取该 `[Device][TS]` 槽位时创建 `RawDevice` 并走初始化：

- [`Init()`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/device/device.hpp#L189)（纯虚）：初始化驱动、获取设备属性、创建资源池。
- [`Start()`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/device/device.hpp#L192)（纯虚）：启动调度引擎（Engine）、创建主流（PrimaryStream）。
- [`Stop()`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/device/device.hpp#L195)（纯虚）：在引用计数归零、`DeviceRelease` 时停止调度、释放资源。

普通 [aclrtSetDevice](../apis/device_management/aclrt_set_device.md) 与 `aclrtResetDevice` 按次数配对，管理 [Primary Context](context_thread_binding_model.md) 的引用。底层 `DeviceRetain`/`DeviceRelease` 另行维护 Device 引用，普通释放路径在该槽位引用归零时才停止设备。`aclrtResetDeviceForce` 无需按次数配对。

## 每 Device 持有的资源池

设计文档将 `RawDevice` 持有的核心组件列为：

| 组件 | 职责 |
| --- | --- |
| Engine | 调度引擎，提交/调度任务 |
| MemoryPool / MemoryPoolManager | 设备内存池（见 [Memory 模型](memory_allocation_model.md)） |
| EventPool | Event 对象池（`IsSupportEventPool` 判定） |
| DeviceSqCqPool | SQ/CQ 池，多 Stream 共享复用（见 [Stream SQ/CQ 机制](stream_sqcq_async_mechanism.md)） |
| TaskFactory | Device 粒度任务对象分配（见 [Task 管理](task_management_model.md)） |
| PrimaryStream | Device 主流 |

资源池可减少反复申请和释放的开销。具体启用哪些池取决于设备能力。

## 任务回收线程（按 Device 粒度）

启用发送与回收分离时，多个 Stream 可共用 Device 的回收线程。

- [`SubmitTask`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/device/device.hpp#L218) 提交任务；在 Stream 同步的轮询路径中，可经 `device_->WakeUpRecycleThread()` 唤醒回收线程。
- `GetIsDoingRecycling()` 标记回收线程是否在运行，避免重复唤醒。
- 需要关注完成报告的任务还要等待回收，参见 [Stream 同步机制](stream_sqcq_async_mechanism.md)。

## 状态与异常处理

- [`GetDeviceStatus()`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/device/device.hpp#L238)是 Device 的内部状态接口。
- `rtDeviceStatusQuery` 查询各 TS 的 Watchdog 状态。任一 TS 异常即报告 `RT_DEVICE_STATUS_ABNORMAL`，否则报告 `RT_DEVICE_STATUS_NORMAL`。

## 适用条件与失效边界

- 适用：理解 Device 初始化/释放时序、资源池组成与回收线程归属。
- 失效边界：具体资源池集合、Engine/驱动实现随代际（driver v100/v200/v201）与芯片 `config/` 不同；`IsSupportEventPool` 等能力按平台差异；状态枚举与错误处理路径以实际驱动返回为准。
- 验证方式：以 `device/device.hpp`、`device/raw_device.hpp` 与 `runtime.hpp` 的 `DeviceRetain`/`DeviceRelease` 为准；设计文档 `docs/zh/design/modules/device/device.md` 作导读。

## 相关知识

- [Runtime 分层架构与进程/对象模型](layered_architecture.md)——Device 的三层继承与在对象模型中的位置
- [Context 线程关联与 Primary Context 引用计数模型](context_thread_binding_model.md)——Device 与 Primary Context 的 [Device][TS] 配对
- [Stream SQ/CQ 异步执行与任务回收机制](stream_sqcq_async_mechanism.md)——回收线程与 Stream 同步的配合
- [Device 管理 API](../apis/device_management/index.md)——Device 设置、查询、P2P 与 Reset 接口
