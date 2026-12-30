---
type: API
title: aclrtSetStreamFailureMode
description: "设置任务失败后继续执行或遇错即停。每条 Stream 只设置一次，遇错即停会影响同一 Context 下的其他 Stream。"
tags:
- task.lookup
- task.debugging
- topic.implementation.error_handling
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/06_stream_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/stream.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T07:44:03Z'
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

# aclrtSetStreamFailureMode

## 功能说明

指定 Stream 上的任务失败后是否继续执行后续任务。

## 函数原型

```c
aclError aclrtSetStreamFailureMode(aclrtStream stream, uint64_t mode)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输入 | 待操作 Stream。 |
| mode | 输入 | `ACL_CONTINUE_ON_FAILURE`（默认，失败后继续执行）或 `ACL_STOP_ON_FAILURE`（遇错即停）。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 不支持已绑定模型运行实例的 Stream 或使用 `ACL_STREAM_DEVICE_USE_ONLY` 创建的 Stream。
- 每条 Stream 只能调用一次本接口。当前实现中，重复设置相同模式可能成功，但不应依赖这一行为。不支持从 `ACL_STOP_ON_FAILURE` 切回 `ACL_CONTINUE_ON_FAILURE`。
- 设置遇错即停后，同一 Context 下的其他 Stream 也采用遇错即停模式。触发遇错即停后，不支持再下发新任务。
- 950、A3、A2 支持传入 `stream = NULL` 设置默认 Stream 的失败模式。910、310P、310B 不支持指定默认 Stream。
- IPV350、Hisilicon5162A 不支持本接口。

## 最小调用示例

- [`1_basic_features/event/0_event_status/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/event/0_event_status/main.cpp#L38)
- [`1_basic_features/event/1_event_timestamp/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/event/1_event_timestamp/main.cpp#L41)
- [`1_basic_features/stream/0_simple_stream/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/stream/0_simple_stream/main.cpp#L52)
