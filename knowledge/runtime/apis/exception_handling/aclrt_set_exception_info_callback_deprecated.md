---
type: API
title: aclrtSetExceptionInfoCallback(deprecated)
description: 设置进程级异常回调函数。已废弃，请使用 aclrtExceptionInfoCallbackRegister / aclrtExceptionInfoCallbackUnregister。若多次设置以最后一次为准。不影响通过 Register 接口注册的回调函数。
tags:
- task.lookup
- task.debugging
- topic.implementation.error_handling
- topic.implementation.callback
- topic.implementation.api_layer.c_api
- topic.quality.compatibility.deprecation
status: stable
sources:
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/13_exception_handling.md
    role: primary
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
    role: header
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/callback.cpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/common/task_fail_callback_data_manager.cc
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

# aclrtSetExceptionInfoCallback(deprecated)

## 功能说明

设置进程级异常回调函数。自 CANN 9.2.0 起标记为废弃。请使用 [aclrtExceptionInfoCallbackRegister](aclrt_exception_info_callback_register.md) / [aclrtExceptionInfoCallbackUnregister](aclrt_exception_info_callback_unregister.md)。若多次设置以最后一次为准。不影响通过 Register 接口注册的回调函数。

## 函数原型

```c
aclError aclrtSetExceptionInfoCallback(aclrtExceptionInfoCallback callback)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| callback | 输入 | 指定要注册的回调函数。函数原型：typedef void (*aclrtExceptionInfoCallback)(aclrtExceptionInfo *exceptionInfo)。传入NULL可清空回调。 |

## 返回值说明

返回0表示成功，其他值表示失败。

## 约束说明

- 应在执行异步任务前设置回调函数。回调内应避免申请或释放资源、同步 Stream 或 Device、下发或终止任务，否则可能出错或死锁。
- `exceptionInfo` 由 Runtime 管理，仅在本次回调执行期间有效。不得保存、释放或修改该指针及其内容。
