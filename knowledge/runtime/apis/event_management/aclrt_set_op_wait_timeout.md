---
type: API
title: aclrtSetOpWaitTimeout
description: "设置进程内后续 aclrtStreamWaitEvent 任务的等待超时，单位为秒，0 表示不超时。310P 不支持。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/runtime.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/config/dc/dev_info_reg.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/device/device.hpp
  role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:23:35Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '910'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtSetOpWaitTimeout

## 功能说明

设置当前进程后续调用 [aclrtStreamWaitEvent](aclrt_stream_wait_event.md) 下发的任务等待 Event 完成的超时时间。默认不超时，多次设置以最后一次为准。等待超时时，由同步等待接口返回错误。

## 函数原型

```c
aclError aclrtSetOpWaitTimeout(uint32_t timeout)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| timeout | 输入 | 超时时间（秒）。0 表示不超时。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 调用本接口前需先调用 [aclInit](../runtime_configuration/acl_init.md)。
- Atlas 推理系列产品（310P）、IPV350 和 Hisilicon5162A 不支持本接口。
