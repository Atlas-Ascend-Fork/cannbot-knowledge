---
type: API
title: aclrtCreateEvent
description: "创建用于计时或跨 Stream 同步的 Event；首次 Record 才申请硬件资源，可能阻塞，不支持 aclrtResetEvent。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_event.cc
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

# aclrtCreateEvent

## 功能说明

创建 Event，可用于统计两个 Event 之间的耗时、多 Stream 同步等场景。

- 默认创建路径通过 `rtEventCreate` 使用 `RT_EVENT_DEFAULT`。
- 创建时并不实际申请硬件资源，资源在首次 [aclrtRecordEvent](aclrt_record_event.md) 时按需分配。

## 函数原型

```c
aclError aclrtCreateEvent(aclrtEvent *event)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| event | 输出 | 用于接收 Event 的非空指针。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 本接口创建的 Event 不支持在 [aclrtResetEvent](aclrt_reset_event.md) 中使用，否则行为未定义。
- 首次 Record 时可能因等待资源而阻塞。
- 单个 Device 支持的 Event 最大数为 950/A3/A2/310b 各 65536，310p 为 1023，910 为 65535，Hisilicon5162A 为 768。
- IPV350 不支持。

## 最小调用示例

- [`1_basic_features/event/0_event_status/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/event/0_event_status/main.cpp#L39)
- [`1_basic_features/event/1_event_timestamp/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/event/1_event_timestamp/main.cpp#L42)
- [`1_basic_features/stream/2_multi_stream/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/stream/2_multi_stream/main.cpp#L45)
