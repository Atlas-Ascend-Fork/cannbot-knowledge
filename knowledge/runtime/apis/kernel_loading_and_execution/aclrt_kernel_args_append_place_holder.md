---
type: API
title: aclrtKernelArgsAppendPlaceHolder
description: 为placeholder参数占位，返回paramHandle占位符。所有参数追加后可通过 GetPlaceHolderBuffer 获取缓冲区地址。
tags:
- task.lookup
- topic.implementation.kernel_launch
- topic.implementation.api_layer.c_api
status: stable
sources:
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/14_Kernel_loading_and_execution.md
    role: primary
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
    role: header
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/kernel.cpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_kernel.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_handle_guard.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_kernel_args.cc
    role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:04:10Z'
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

# aclrtKernelArgsAppendPlaceHolder

## 功能说明

为placeholder参数占位，返回paramHandle占位符。所有参数追加后可通过 GetPlaceHolderBuffer 获取缓冲区地址。

## 函数原型

```c
aclError aclrtKernelArgsAppendPlaceHolder(aclrtArgsHandle argsHandle, aclrtParamHandle *paramHandle)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| argsHandle | 输入 | 参数列表句柄。 |
| paramHandle | 输出 | 参数句柄（占位符）。 |

## 返回值说明

返回0表示成功，其他值表示失败。

## 约束说明

委托 `rtsKernelArgsAppendPlaceHolder(argsHandle, paramHandle)` 到 RTS 层。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`2_advanced_features/kernel/0_launch_kernel/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/kernel/0_launch_kernel/main.cpp#L125)
