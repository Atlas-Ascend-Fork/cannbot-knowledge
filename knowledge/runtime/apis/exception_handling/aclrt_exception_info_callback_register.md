---
type: API
title: aclrtExceptionInfoCallbackRegister
description: 注册进程级异常回调函数。支持注册多个不同函数指针的回调函数，与废弃接口可共存。
tags:
- task.lookup
- task.debugging
- topic.implementation.error_handling
- topic.implementation.callback
- topic.implementation.api_layer.c_api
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

# aclrtExceptionInfoCallbackRegister

## 功能说明

注册进程级异常回调函数。支持注册多个不同函数指针的回调函数，与废弃接口可共存。

重复注册同一函数指针会成功，仅保留最后一次注册信息。若同一函数也通过 `aclrtSetExceptionInfoCallback` 设置，两条注册项相互独立，一次异常通知会调用该函数两次，顺序不保证。

## 函数原型

```c
aclError aclrtExceptionInfoCallbackRegister(aclrtExceptionInfoCallback callback)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| callback | 输入 | 指定要注册的回调函数，不能为NULL。函数原型：typedef void (*aclrtExceptionInfoCallback)(aclrtExceptionInfo *exceptionInfo)。 |

## 返回值说明

返回0表示成功，返回其他值表示失败。`callback` 为 NULL 时返回 `ACL_ERROR_RT_PARAM_INVALID`。

## 约束说明

- 在执行异步任务前完成注册。回调内应避免申请或释放资源、同步 Stream 或 Device、下发或终止任务，否则可能出错或死锁。
- `exceptionInfo` 由 Runtime 管理，仅在本次回调期间有效。不得保存、释放或修改该指针及其内容。
- 同一回调可能被不同线程并发调用，需自行保证数据访问安全。Runtime 不隔离回调异常，抛出异常可能中断其他回调及后续异常处理。
