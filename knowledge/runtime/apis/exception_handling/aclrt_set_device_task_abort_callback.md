---
type: API
title: aclrtSetDeviceTaskAbortCallback
description: 注册回调函数，用于在调用 aclrtDeviceTaskAbort 接口前后触发该回调函数。不支持重复注册。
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
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/runtime.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/context/context_manage.cc
    role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
- 'a3'
- 'a2'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtSetDeviceTaskAbortCallback

## 功能说明

注册回调函数，用于在调用 [aclrtDeviceTaskAbort](aclrt_device_task_abort.md) 接口前后触发该回调函数。不支持重复注册。

## 函数原型

```c
aclError aclrtSetDeviceTaskAbortCallback(const char *regName, aclrtDeviceTaskAbortCallback callback, void *args)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| regName | 输入 | 唯一且非空的注册名称，字符串必须以 `\0` 结尾。 |
| callback | 输入 | 回调函数指针。非NULL表示注册，NULL表示取消注册。原型：typedef int32_t (*`aclrtDeviceTaskAbortCallback`)(int32_t deviceId, `aclrtDeviceTaskAbortStage` stage, uint32_t timeout, void*args) |
| args | 输入 | 待传递给回调函数的用户数据指针。 |

## 返回值说明

返回0表示成功，其他值表示失败。

## 约束说明

- 同一 `regName` 不支持重复注册。取消注册时使用原名称并将 `callback` 设为 NULL。
- `stage` 为 `ACL_RT_DEVICE_TASK_ABORT_PRE` 或 `ACL_RT_DEVICE_TASK_ABORT_POST`。`timeout` 是进入该阶段时任务终止流程剩余的等待时间，单位为毫秒。若调用 `aclrtDeviceTaskAbort` 时指定 0 表示永久等待，传给回调的值也为 0。
