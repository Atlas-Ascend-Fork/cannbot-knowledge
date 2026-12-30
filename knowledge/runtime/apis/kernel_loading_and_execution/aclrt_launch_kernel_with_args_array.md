---
type: API
title: aclrtLaunchKernelWithArgsArray
description: 使用参数数组传递核函数入参并启动计算任务。异步接口。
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
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/kernel_utils.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-04_Structs.md
    role: supporting
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/config/dc/dev_info_reg.cc
    role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:42:21Z"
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

# aclrtLaunchKernelWithArgsArray

## 功能说明

使用参数数组传递核函数入参并启动计算任务。异步接口。

## 函数原型

```c
aclError aclrtLaunchKernelWithArgsArray(void *func, uint32_t numBlocks, aclrtStream stream, aclrtLaunchKernelCfg *cfg, void **args)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| func | 输入 | 内核函数指针或 aclrtFuncHandle 句柄。 |
| numBlocks | 输入 | 指定执行核函数的核数，必须大于 0。 |
| stream | 输入 | 指定执行任务的Stream。 |
| cfg | 输入 | 无需指定配置时可传 `NULL`。在 Atlas 推理系列产品（310P）上，下发非 AI CPU 的 MIX 算子时须同时配置 `engineType` 和 `blockDimOffset`。 |
| args | 输入 | 参数数组指针，每个元素指向Host侧参数数据。 |

## 返回值说明

返回0表示成功，其他值表示失败。

## 约束说明

- 不支持下发 AI CPU 算子，否则返回 `ACL_ERROR_RT_FEATURE_NOT_SUPPORT`。
- `args` 的元素数量和顺序必须与核函数参数一致，否则会导致未定义行为。

## 最小调用示例

- [`2_advanced_features/kernel/5_fdtd_stencil/fdtd_stencil.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/kernel/5_fdtd_stencil/fdtd_stencil.cpp#L57)
