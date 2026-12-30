---
type: API
title: aclrtEventGetTimestamp
description: "获取 Event 完成时相对 AI 处理器系统启动的时间戳，单位微秒；须先 Record 并同步 Stream。"
tags:
- task.lookup
- topic.implementation.resource_query
- topic.performance.analysis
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_event.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/event/event.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/event/event_david.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_event.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/event/event.hpp
  role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:04:10Z'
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

# aclrtEventGetTimestamp

## 功能说明

获取 Event 的执行结束时间点（从 AI 处理器系统启动以来的时间，单位为微秒）。

内部行为 （固定 commit `26da5db6` 源码结论）：

- 委托 `rtEventGetTimeStamp(timestamp, event)` 到 RTS 层。

## 函数原型

```c
aclError aclrtEventGetTimestamp(aclrtEvent event, uint64_t *timestamp)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| event | 输入 | 查询的 Event。 |
| timestamp | 输出 | 执行结束时间点（微秒）。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 使用 `aclrtCreateEvent` 创建 Event，或在带 flag 的创建接口中启用 `ACL_EVENT_TIME_LINE`。不支持 IPC Event、`ACL_EVENT_EXTERNAL` 类型或正在捕获的 Event。
- 需先 Record Event 并调用 [aclrtSynchronizeStream](../stream_management/aclrt_synchronize_stream.md) 确保任务完成。
- IPV350 不支持。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`1_basic_features/event/1_event_timestamp/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/event/1_event_timestamp/main.cpp#L59)
