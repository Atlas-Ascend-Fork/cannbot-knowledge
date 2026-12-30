---
type: API
title: aclrtLaunchKernelWithHostArgs
description: 指定任务下发的配置信息，使用 Host 内存参数值启动计算任务。异步接口。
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

# aclrtLaunchKernelWithHostArgs

## 功能说明

指定任务下发的配置信息，使用 Host 内存参数值启动计算任务。异步接口。

## 函数原型

```c
aclError aclrtLaunchKernelWithHostArgs(aclrtFuncHandle funcHandle, uint32_t numBlocks, aclrtStream stream, aclrtLaunchKernelCfg *cfg, void *hostArgs, size_t argsSize, aclrtPlaceHolderInfo *placeHolderArray, size_t placeHolderNum)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| funcHandle | 输入 | 核函数句柄。 |
| numBlocks | 输入 | 指定执行核函数的核数，必须大于 0。 |
| stream | 输入 | 指定执行任务的 Stream。 |
| cfg | 输入 | 无需指定配置时可传 `NULL`。在 Atlas 推理系列产品（310P）上，下发非 AI CPU 的 MIX 算子时须同时配置 `engineType` 和 `blockDimOffset`。 |
| hostArgs | 输入 | 存放核函数全部入参的 Host 内存地址，不能为空。 |
| argsSize | 输入 | `hostArgs` 的字节数，必须大于 0。 |
| placeHolderArray | 输入 | 占位符数组。`addrOffset` 和 `dataOffset` 分别指定待刷新地址和对应数据在 `hostArgs` 中的偏移。 |
| placeHolderNum | 输入 | placeholder数组大小。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- `argsSize` 不能超过 `UINT32_MAX`。

## 最小调用示例

- [`2_advanced_features/kernel/2_binary_enumerate_functions/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/kernel/2_binary_enumerate_functions/main.cpp#L65)
- [`2_advanced_features/kernel/3_binary_get_function_count/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/kernel/3_binary_get_function_count/main.cpp#L198)
- [`2_advanced_features/kernel/6_memory_loaded_vector_add/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/kernel/6_memory_loaded_vector_add/main.cpp#L80)
