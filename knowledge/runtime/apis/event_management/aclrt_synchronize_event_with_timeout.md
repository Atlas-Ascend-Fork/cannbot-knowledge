---
type: API
title: aclrtSynchronizeEventWithTimeout
description: "阻塞 Host 当前线程等待 Event 完成，超时可设为 1 至 INT_MAX 毫秒或用 -1 永久等待，不支持传 0 轮询。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/inc/api.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/event/event.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/event/event_david.cc
  role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:23:35Z'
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

# aclrtSynchronizeEventWithTimeout

## 功能说明

阻塞 Host 当前线程，等待 Event 捕获的任务完成。与 [aclrtSynchronizeEvent](aclrt_synchronize_event.md) 相比，本接口可指定超时时间。

## 函数原型

```c
aclError aclrtSynchronizeEventWithTimeout(aclrtEvent event, int32_t timeout)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| event | 输入 | 需等待的 Event。 |
| timeout | 输入 | 超时时间，单位为毫秒。传 `-1` 表示永久等待，指定超时时间时取值为 `1` 至 `INT_MAX`。 |

## 返回值说明

返回 0 表示成功，超时返回 `ACL_ERROR_RT_EVENT_SYNC_TIMEOUT`，其他非 0 值表示其他错误。

## 约束说明

- `timeout` 不能为 `0`。如需轮询，可对支持状态查询的 Event 调用 [aclrtQueryEventStatus](aclrt_query_event_status.md)。
- 不支持同步已关联捕获流、正在捕获或以 `ACL_EVENT_EXTERNAL` 创建的 Event。
- 若 Event 最近一次记录所在的 Stream 已绑定模型，还需满足外部 Record 或 Wait 条件（`ACL_EVENT_RECORD_EXTERNAL` 或 `ACL_EVENT_WAIT_EXTERNAL`），才能通过模型绑定检查。
- IPV350 不支持本接口。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`1_basic_features/stream/2_multi_stream/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/stream/2_multi_stream/main.cpp#L72)
