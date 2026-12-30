---
type: API
title: aclrtLaunchSIMTKernelWithHostArgs
description: 使用 Host 内存参数启动 SIMT 核函数计算任务。异步接口。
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
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error_standard_soc.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/device/device_properties.h
    role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-29T12:13:38Z"
platforms:
- '950'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtLaunchSIMTKernelWithHostArgs

## 功能说明

使用 Host 内存参数启动 SIMT 核函数计算任务。异步接口。

## 函数原型

```c
aclError aclrtLaunchSIMTKernelWithHostArgs(void *func, dim3 gridDim, dim3 blockDim, size_t dynUbufSize, aclrtStream stream, aclrtLaunchKernelCfg *cfg, void *hostArgs, size_t argsSize, aclrtPlaceHolderInfo *placeHolderArray, size_t placeHolderNum)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| func | 输入 | 内核函数指针或 aclrtFuncHandle 句柄。 |
| gridDim | 输入 | 各方向的线程块数。X 为 [1, 2147483647]，Y、Z 均为 [1, 65535]。 |
| blockDim | 输入 | 每个线程块各方向的线程数。X、Y、Z 均为 [1, 2048]，乘积不得超过 2048。 |
| dynUbufSize | 输入 | SIMT算子UB动态内存大小（Byte）。 |
| stream | 输入 | 指定执行任务的 Stream。 |
| cfg | 输入 | 任务下发配置信息。可传NULL。 |
| hostArgs | 输入 | 存放核函数全部入参的 Host 内存地址，不能为空。 |
| argsSize | 输入 | `hostArgs` 的字节数。入口校验要求 `0 < argsSize <= UINT32_MAX`。 |
| placeHolderArray | 输入 | placeholder参数数组。 |
| placeHolderNum | 输入 | placeholder数组大小。 |

## 返回值说明

返回0表示成功，其他值表示失败。

## 约束说明

- 核函数须支持 SIMT，并包含参数摘要信息。
- `hostArgs` 中的入参需按核函数参数顺序紧凑排列，`argsSize` 必须与实际参数总大小一致。
- `placeHolderNum` 大于 0 时，`placeHolderArray` 不能为空。各占位符的地址偏移必须与其在 `hostArgs` 中的实际位置对应，`addrOffset` 和 `dataOffset` 都必须小于 `argsSize`。
