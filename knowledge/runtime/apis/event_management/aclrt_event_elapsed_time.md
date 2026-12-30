---
type: API
title: aclrtEventElapsedTime
description: "计算同一 Stream 中两个 Event 记录点之间的耗时，单位毫秒；须先同步 Stream，确保两者已完成。"
tags:
- task.lookup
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_event.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_event.cc
  role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:42:21Z"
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

# aclrtEventElapsedTime

## 功能说明

统计两个 Event 之间的耗时。可通过 [aclrtCreateEvent](aclrt_create_event.md) 或 [aclrtCreateEventWithFlag](aclrt_create_event_with_flag.md) 创建 Event，在同一 Stream 上记录起止 Event，待 Stream 同步完成后再测时。

## 函数原型

```c
aclError aclrtEventElapsedTime(float *ms, aclrtEvent startEvent, aclrtEvent endEvent)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| ms | 输出 | 耗时（毫秒）的指针。 |
| startEvent | 输入 | 起始 Event。 |
| endEvent | 输入 | 结尾 Event。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 需在同一个 Stream 中调用 [aclrtRecordEvent](aclrt_record_event.md) 等接口记录起止 Event，并先调用 [aclrtSynchronizeStream](../stream_management/aclrt_synchronize_stream.md) 确保任务完成。
- 起始或结束 Event 同时满足以下三个条件时，不支持测时。
  1. 用 `aclrtCreateEventWithFlag` 或 `aclrtCreateEventExWithFlag` 创建，且 `flag` 包含 `ACL_EVENT_TIME_LINE`。
  2. 用 `aclrtRecordEvent` 记录，或用 `aclrtRecordEventWithFlag` 记录且 `flag` 为 `ACL_EVENT_RECORD_DEFAULT`。
  3. 记录起止 Event 的 Stream 已通过 `aclmdlRIBindStream` 绑定至模型。
- IPV350 不支持。

## 最小调用示例

- [`1_basic_features/event/1_event_timestamp/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/event/1_event_timestamp/main.cpp#L63)
