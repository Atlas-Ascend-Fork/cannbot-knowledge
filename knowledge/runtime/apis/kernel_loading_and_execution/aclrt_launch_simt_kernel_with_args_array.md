---
type: API
title: aclrtLaunchSIMTKernelWithArgsArray
description: 使用参数数组传递SIMT核函数入参并启动计算任务。异步接口。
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
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_standard_soc.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_handle_guard.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error_standard_soc.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/device/device_properties.h
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/launch/aix_starsv2.cc
    role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtLaunchSIMTKernelWithArgsArray

## 功能说明

使用参数数组传递SIMT核函数入参并启动计算任务。异步接口。

- dim3 转为 rtDim3；cfg 转为 rtKernelLaunchCfg_t；委托 `rtLaunchSIMTKernelWithArgsArray(func, rtGridDim, rtBlockDim, dynUbufSize, stream, rt_cfg, args)` 到 RTS 层。

## 函数原型

```c
aclError aclrtLaunchSIMTKernelWithArgsArray(void *func, dim3 gridDim, dim3 blockDim, size_t dynUbufSize, aclrtStream stream, aclrtLaunchKernelCfg *cfg, void **args)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| func | 输入 | 可传 `aclrtFuncHandle` 句柄。用毕昇编译器混合编译 Ascend C 自定义算子的 Host 和 Device 代码时，也可传 `__global__` 声明的核函数名（如 `myKernel`）。 |
| gridDim | 输入 | 各方向的线程块数。X 为 [1, 2147483647]，Y、Z 均为 [1, 65535]。 |
| blockDim | 输入 | 每个线程块各方向的线程数。X、Y、Z 均为 [1, 2048]，乘积不得超过 2048。 |
| dynUbufSize | 输入 | SIMT算子UB动态内存大小（Byte）。优先于 `cfg` 中的 `ACL_RT_LAUNCH_KERNEL_ATTR_DYN_UBUF_SIZE`。 |
| stream | 输入 | 指定执行任务的Stream。 |
| cfg | 输入 | 任务下发配置信息。可传NULL。 |
| args | 输入 | 参数数组指针，每个元素指向Host侧参数数据。 |

## 返回值说明

返回0表示成功，其他值表示失败。

## 约束说明

须使用包含参数信息的 SIMT 核函数。有参数时 `args` 不能为空。数组元素的顺序和数量必须与核函数参数一致，否则行为未定义。
