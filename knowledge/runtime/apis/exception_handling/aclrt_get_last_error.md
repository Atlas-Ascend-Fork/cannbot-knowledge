---
type: API
title: aclrtGetLastError
description: 获取当前线程的Runtime错误码，获取后清空当前线程的错误码。无新增错误码前返回 ACL_SUCCESS。
tags:
- task.lookup
- task.debugging
- topic.implementation.error_handling
- topic.implementation.api_layer.c_api
status: stable
sources:
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/13_exception_handling.md
    role: primary
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
    role: header
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/context.cpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/common/inner_thread_local.cpp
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

# aclrtGetLastError

## 功能说明

获取当前线程的Runtime错误码，获取后清空当前线程的错误码。无新增错误码前返回 ACL_SUCCESS。

- 校验 level 必须为 ACL_RT_THREAD_LEVEL；委托 `rtGetLastError(rtLevel)` 到 RTS 层。

## 函数原型

```c
aclError aclrtGetLastError(aclrtLastErrLevel level)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| level | 输入 | 指定获取错误码的级别，当前仅支持线程级别（ACL_RT_THREAD_LEVEL）。 |

## 返回值说明

返回当前线程的 Runtime 错误码并将其清为 `ACL_SUCCESS`。在出现新错误之前，再次读取返回 `ACL_SUCCESS`。

## 约束说明

传入 `ACL_RT_THREAD_LEVEL` 以外的级别会返回 `ACL_ERROR_INVALID_PARAM`。

## 最小调用示例

- [`0_quickstart/1_error_handling/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/1_error_handling/main.cpp#L67)
- [`2_advanced_features/callback/2_callback_exception/exception_callback_sample.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/callback/2_callback_exception/exception_callback_sample.cpp#L42)
