---
type: API
title: aclrtGetArgsFromExceptionInfo
description: 从 aclrtExceptionInfo 获取 Device 侧参数缓冲区地址和字节长度。支持 AI Core 异常、AI CPU 异常和 AI Core 与 CCU 的融合异常。
tags:
- task.lookup
- task.debugging
- topic.implementation.error_handling
- topic.implementation.api_layer.c_api
status: stable
sources:
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/14_Kernel_loading_and_execution.md
    role: primary
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
    role: header
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/callback.cpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/task_manager.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/davinci/davinci_kernel_task.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/adump/adump/exception/dump_args.cpp
    role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-24T03:46:47Z'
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

# aclrtGetArgsFromExceptionInfo

## 功能说明

从 aclrtExceptionInfo 异常信息中获取算子执行任务的 Device 侧参数缓冲区地址和字节长度。配合 [aclrtBinarySetExceptionCallback](aclrt_binary_set_exception_callback.md) 使用。

## 函数原型

```c
aclError aclrtGetArgsFromExceptionInfo(const aclrtExceptionInfo *info, void **devArgsPtr, uint32_t *devArgsLen)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| info | 输入 | 异常信息指针。仅支持 AI Core 异常、AI CPU 异常和 AI Core 与 CCU 的融合异常。 |
| devArgsPtr | 输出 | 算子执行任务的 Device 侧参数缓冲区地址。 |
| devArgsLen | 输出 | 参数缓冲区的长度，单位为字节。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。`info` 为空指针或异常类型不受支持时，返回 `ACL_ERROR_INVALID_EXCEPTION_INFO`。

## 最小调用示例

- [`2_advanced_features/callback/2_callback_exception/exception_callback_sample.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/callback/2_callback_exception/exception_callback_sample.cpp#L96)
