---
type: API
title: aclrtLaunchKernelV2
description: 指定任务下发配置信息，并启动对应算子的计算任务。核函数参数值存放在 Device 内存。异步接口。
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

# aclrtLaunchKernelV2

## 功能说明

指定任务下发配置信息，并启动对应算子的计算任务。核函数参数值存放在 Device 内存。异步接口。

## 函数原型

```c
aclError aclrtLaunchKernelV2(aclrtFuncHandle funcHandle, uint32_t numBlocks, const void *argsData, size_t argsSize, aclrtLaunchKernelCfg *cfg, aclrtStream stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| funcHandle | 输入 | 核函数句柄。 |
| numBlocks | 输入 | 指定执行核函数的核数，必须大于 0。 |
| argsData | 输入 | 存放核函数全部入参的 Device 内存地址，不能为空。该内存须位于执行任务的同一 Device 上。 |
| argsSize | 输入 | `argsData` 的字节数，必须大于 0。 |
| cfg | 输入 | 无需指定配置时可传 `NULL`。在 Atlas 推理系列产品（310P）上，下发非 AI CPU 的 MIX 算子时须同时配置 `engineType` 和 `blockDimOffset`。 |
| stream | 输入 | 指定执行任务的 Stream。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。核函数句柄无效时可返回 `ACL_ERROR_RT_INVALID_HANDLE`。

## 约束说明

- `argsSize` 不能超过 `UINT32_MAX`。
