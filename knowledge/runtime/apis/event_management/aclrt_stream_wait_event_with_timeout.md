---
type: API
title: aclrtStreamWaitEventWithTimeout
description: "向指定 Stream 异步下发 Event 等待任务，支持多个 Stream 等待同一 Event。timeout 单位为毫秒，0 表示不超时。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_event.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/config/dc/dev_info_reg.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/config/cloud/dev_info_reg.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/event/event_task_arch5162.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/event/event.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/event/event_task.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc
  role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-23T07:08:30Z"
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

# aclrtStreamWaitEventWithTimeout

## 功能说明

阻塞指定 Stream 的运行，直到指定的 Event 完成或等待超时。支持多个 Stream 等待同一个 Event。该接口为异步接口。

## 函数原型

```c
aclError aclrtStreamWaitEventWithTimeout(aclrtStream stream, aclrtEvent event, int32_t timeout)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输入 | 指定 Stream。 |
| event | 输入 | 需等待的 Event。 |
| timeout | 输入 | 超时时间，单位为毫秒。取值须大于等于 0，0 表示永不超时。 |

## 返回值说明

返回 0 表示调用成功，其他值表示失败。调用成功不代表 Event 已完成，等待超时产生的执行错误可在后续同步接口中返回。

## 约束说明

- Atlas 推理系列产品（310P）、Atlas 训练系列产品（早期 910）不支持通过本接口设置具体的等待超时时间，传入正数时按 0 处理。
- 对于 Hisilicon5162A，当 `timeout` 大于 0 时，超时时间固定为 2.15 秒，不随参数值变化。
- IPV350 不支持本接口。
