---
type: API
title: aclrtCreateEventExWithFlag
description: "创建用于计时、同步、进度跟踪或 IPC 的 Event。同步资源按需申请，不支持 ResetEvent、QueryEvent 和 QueryEventWaitStatus。"
tags:
- task.lookup
- topic.implementation.resource_lifecycle
- topic.implementation.cross_process
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/07_event_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/event.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/event/event.cc
  role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtCreateEventExWithFlag

## 功能说明

创建带 flag 的 Event。普通 Event 的创建数量不受硬件 Event 数量限制。支持 ACL_EVENT_TIME_LINE、ACL_EVENT_SYNC、ACL_EVENT_CAPTURE_STREAM_PROGRESS、ACL_EVENT_IPC。

## 函数原型

```c
aclError aclrtCreateEventExWithFlag(aclrtEvent *event, uint32_t flag)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| event | 输出 | 用于接收 Event 的非空指针。 |
| flag | 输入 | 位图。`ACL_EVENT_TIME_LINE` (0x08) 记录时间戳，会影响性能。`ACL_EVENT_SYNC` (0x01) 用于多 Stream 同步。`ACL_EVENT_CAPTURE_STREAM_PROGRESS` (0x02) 跟踪执行进度。前三项可按位或组合。`ACL_EVENT_IPC` (0x40) 用于进程间通信，须单独使用。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 本接口创建的 Event 不支持 [aclrtResetEvent](aclrt_reset_event.md)、aclrtQueryEvent（deprecated）、[aclrtQueryEventWaitStatus](aclrt_query_event_wait_status.md)。
- 普通跨 Stream 等待需包含 `ACL_EVENT_SYNC`。同步 Event 在 Record 时按需申请硬件资源，可能因等待资源而阻塞。
- 单个 Device 的硬件 Event 上限为 950/A3/A2/310b 各 65536，310p 为 1023，910 为 65535，Hisilicon5162A 为 768。
- 950DT 和 Hisilicon5162A 不支持 `ACL_EVENT_IPC`。IPC Event 还不支持 `aclrtEventElapsedTime`、`aclrtEventGetTimestamp`、`aclrtGetEventId` 和模型捕获。进程间同步需导出句柄，由另一进程打开后等待。
- IPV350 不支持。

## 最小调用示例

- [`2_advanced_features/ipcevent/0_ipcevent/proc_a.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/ipcevent/0_ipcevent/proc_a.cpp#L39)
- [`2_advanced_features/ipcevent/1_ipcevent_multi_device/proc_a.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/ipcevent/1_ipcevent_multi_device/proc_a.cpp#L79)
- [`2_advanced_features/model_ri/4_model_sync_external/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/model_ri/4_model_sync_external/main.cpp#L42)
