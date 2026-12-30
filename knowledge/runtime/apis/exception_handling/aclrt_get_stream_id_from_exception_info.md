---
type: API
title: aclrtGetStreamIdFromExceptionInfo
description: 获取异常信息中的Stream ID。在异常回调函数中调用，读取 aclrtExceptionInfo 结构体中的 Stream ID 字段。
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
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/callback.cpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_base_rt.h
    role: supporting
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/engine/engine.cc
    role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:39:40Z'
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

# aclrtGetStreamIdFromExceptionInfo

## 功能说明

获取异常信息中的Stream ID。在异常回调函数中调用，读取 aclrtExceptionInfo 结构体中的 Stream ID 字段。

## 函数原型

```c
uint32_t aclrtGetStreamIdFromExceptionInfo(const aclrtExceptionInfo *info)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| info | 输入 | 异常信息的指针。由Runtime传入，仅在本次回调执行期间有效。 |

## 返回值说明

返回异常信息中的Stream ID。Device 失联、内存不足等异常通知中，该字段可能为 `0xFFFFFFFF`。传入的 `info` 为空指针时也会返回此值。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`2_advanced_features/callback/2_callback_exception/exception_callback_sample.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/callback/2_callback_exception/exception_callback_sample.cpp#L85)
