---
type: API
title: aclrtCreateEventWithFlag
description: "按 flag 创建用于计时、跨 Stream 同步或任务进度跟踪的 Event。ACL_EVENT_EXTERNAL 自 CANN 9.3.0 起废弃。"
tags:
- task.lookup
- topic.implementation.resource_lifecycle
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/07_event_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/event.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/stream.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/event/event.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/event/event_david.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/event_capture.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_david.cc
  role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-23T06:51:28Z"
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

# aclrtCreateEventWithFlag

## 功能说明

按 `flag` 创建 Event，用于计时、跨 Stream 同步或跟踪 Stream 的任务执行进度。

## 函数原型

```c
aclError aclrtCreateEventWithFlag(aclrtEvent *event, uint32_t flag);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| event | 输出 | 用于接收 Event 句柄的指针。 |
| flag | 输入 | Event 标志。`ACL_EVENT_TIME_LINE`、`ACL_EVENT_SYNC` 和 `ACL_EVENT_CAPTURE_STREAM_PROGRESS` 可单独使用或按位或组合。 |

| 标志 | 值 | 用途 |
| --- | --- | --- |
| `ACL_EVENT_TIME_LINE` | 0x08 | 记录时间戳。 |
| `ACL_EVENT_SYNC` | 0x01 | 支持跨 Stream 同步。 |
| `ACL_EVENT_CAPTURE_STREAM_PROGRESS` | 0x02 | 跟踪 Stream 的任务执行进度。 |
| `ACL_EVENT_EXTERNAL` | 0x20 | 用于旧版图捕获流程中的任务更新。 |
| `ACL_EVENT_DEVICE_USE_ONLY` | 0x10 | 仅在 Device 侧使用 Event。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 普通跨 Stream 同步场景下，使用 [aclrtStreamWaitEvent](aclrt_stream_wait_event.md) 或 [aclrtResetEvent](aclrt_reset_event.md) 时，创建 Event 的 `flag` 应包含 `ACL_EVENT_SYNC`。
- 在支持 ACL Graph 的产品上，Runtime 仍兼容旧版图捕获流程。单独使用 `ACL_EVENT_EXTERNAL` 创建 Event 后，同一 Device 上的捕获流与普通流可通过 `aclrtStreamWaitEvent` 同步。该标志不能与 `ACL_EVENT_SYNC` 等其他标志组合。
- `ACL_EVENT_EXTERNAL` 自 CANN 9.3.0 起废弃。在 Ascend 950、Atlas A3、Atlas A2 上，新代码建议通过 [aclrtCreateEventExWithFlag](aclrt_create_event_ex_with_flag.md) 指定 `ACL_EVENT_SYNC` 创建 Event。在捕获中的 Stream 上，使用 [aclrtRecordEventWithFlag](aclrt_record_event_with_flag.md) 指定 `ACL_EVENT_RECORD_EXTERNAL`，或使用 [aclrtStreamWaitEventWithFlag](aclrt_stream_wait_event_with_flag.md) 指定 `ACL_EVENT_WAIT_EXTERNAL` 并将 `timeout` 设为 0。
- `ACL_EVENT_DEVICE_USE_ONLY` 仅 Ascend 950、Atlas A3、Atlas A2、Atlas 推理系列产品支持，不能与其他标志按位或组合。
- IPV350 不支持本接口。
