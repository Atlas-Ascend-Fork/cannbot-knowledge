---
type: API
title: aclrtBinarySetExceptionCallback
description: 注册回调函数，算子执行异常时触发。若多次设置以最后一次为准。
tags:
- task.lookup
- task.debugging
- topic.implementation.error_handling
- topic.implementation.callback
- topic.implementation.api_layer.c_api
status: stable
sources:
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/14_Kernel_loading_and_execution.md
    role: primary
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
    role: header
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/callback.cpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/kernel/program.hpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_fail_callback_manager.cc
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

# aclrtBinarySetExceptionCallback

## 功能说明

在算子执行前为指定二进制句柄注册异常回调。同一句柄多次设置以最后一次为准。AI Core 或 AI CPU 算子执行异常时，可在回调中通过 `aclrtGetArgsFromExceptionInfo` 和 `aclrtGetFuncHandleFromExceptionInfo` 获取任务参数和核函数句柄。

## 函数原型

```c
aclError aclrtBinarySetExceptionCallback(aclrtBinHandle binHandle, aclrtOpExceptionCallback callback, void *userData)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| binHandle | 输入 | 通过 `aclrtBinaryLoadFromFile` 或 `aclrtBinaryLoadFromData` 获取的非空算子二进制句柄。 |
| callback | 输入 | 非空回调函数。原型：typedef void (*aclrtOpExceptionCallback)(aclrtExceptionInfo*exceptionInfo, void *userData) |
| userData | 输入 | 由调用方管理。Runtime 仅保存并透传指针，不复制或释放所指数据。 |

## 返回值说明

返回0表示成功，其他值表示失败。

## 约束说明

更换回调不会终止正在分发的异常通知。须保证回调访问期间数据有效，待所有可能访问旧 `userData` 的回调返回后，才能释放或复用该内存。
