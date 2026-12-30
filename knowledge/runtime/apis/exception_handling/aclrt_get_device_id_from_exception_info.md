---
type: API
title: aclrtGetDeviceIdFromExceptionInfo
description: "在异常回调中获取 Device ID。传入空指针也会返回 0xFFFFFFFF，不能仅凭该值判定 Device 异常。"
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
updated_at: '2026-12-25T10:29:11Z'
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

# aclrtGetDeviceIdFromExceptionInfo

## 功能说明

在异常回调函数中读取 `aclrtExceptionInfo` 中的 Device ID。

## 函数原型

```c
uint32_t aclrtGetDeviceIdFromExceptionInfo(const aclrtExceptionInfo *info)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| info | 输入 | Runtime 传入的异常信息指针，仅在本次回调执行期间有效。 |

## 返回值说明

返回异常信息中的 Device ID。`info` 为空指针时返回 `0xFFFFFFFF`。

## 约束说明

不能仅凭返回值为 `0xFFFFFFFF` 判定 Device 异常。应先确认 `info` 有效，再结合回调中的异常信息判断。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`2_advanced_features/callback/2_callback_exception/exception_callback_sample.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/callback/2_callback_exception/exception_callback_sample.cpp#L89)
