---
type: API
title: aclrtResetEvent
description: "在 Stream 上异步复位 Event 以便复用；仅支持 WithFlag 创建且带 ACL_EVENT_SYNC 的 Event。"
tags:
- task.lookup
- topic.implementation.synchronization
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_david.cc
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

# aclrtResetEvent

## 功能说明

复位 Event，恢复 Event 初始状态，便于 Event 对象重复使用。异步接口。

- 委托 `rtEventReset(event, stream)` 到 RTS 层。

## 函数原型

```c
aclError aclrtResetEvent(aclrtEvent event, aclrtStream stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| event | 输入 | 待复位的非空 Event。 |
| stream | 输入 | 承载复位任务的 Stream。跨 Stream 同步时，通常在等待方 Stream 上调用 `aclrtStreamWaitEvent` 后再复位。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 仅支持复位 [aclrtCreateEventWithFlag](aclrt_create_event_with_flag.md) 创建的、带有 ACL_EVENT_SYNC 标志的 Event。
- 多个 Stream 等待同一 Event 时不建议复位，过早复位可能导致其他 Stream 等待失败。
- IPV350 不支持。

## 最小调用示例

- [`1_basic_features/stream/2_multi_stream/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/stream/2_multi_stream/main.cpp#L58)
