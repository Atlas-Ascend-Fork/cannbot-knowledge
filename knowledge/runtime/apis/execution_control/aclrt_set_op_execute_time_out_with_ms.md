---
type: API
title: aclrtSetOpExecuteTimeOutWithMs
description: 设置算子执行的超时时间，单位为毫秒。当前未在产品中实际支持。
tags:
- task.lookup
- topic.implementation.synchronization
- topic.implementation.api_layer.c_api
status: draft
sources:
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/12_execution_control.md
    role: primary
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
    role: header
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/event.cpp
    role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms: []

source_headers:
- include/external/acl/acl_rt.h
---

# aclrtSetOpExecuteTimeOutWithMs

## 功能说明

设置算子执行的超时时间，单位为毫秒。当前未在产品中实际支持。

- 入口调用 `rtSetOpExecuteTimeOutWithMs(timeout)`。

## 函数原型

```c
aclError aclrtSetOpExecuteTimeOutWithMs(uint32_t timeout)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| timeout | 输入 | 超时时间（毫秒）。0表示使用最大超时时间。 |

## 返回值说明

返回0表示成功，其他值表示失败。

## 约束说明

本版 API 专章列出的产品均不支持该接口。需要设置算子执行超时时间时，可按产品支持情况选用 [aclrtSetOpExecuteTimeOut](aclrt_set_op_execute_time_out.md)（秒）或 [aclrtSetOpExecuteTimeOutV2](aclrt_set_op_execute_time_out_v2.md)（微秒）。
