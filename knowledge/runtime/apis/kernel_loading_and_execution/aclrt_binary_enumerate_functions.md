---
type: API
title: aclrtBinaryEnumerateFunctions
description: 获取算子二进制中指定数量的核函数句柄。
tags:
- task.lookup
- topic.implementation.kernel_launch
- topic.implementation.resource_query
- topic.implementation.api_layer.c_api
status: stable
sources:
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/14_Kernel_loading_and_execution.md
    role: primary
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
    role: header
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/kernel.cpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_standard_soc.cc
    role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:39:13Z"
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

# aclrtBinaryEnumerateFunctions

## 功能说明

获取算子二进制中指定数量的核函数句柄。

## 函数原型

```c
aclError aclrtBinaryEnumerateFunctions(const aclrtBinHandle binHandle, aclrtFuncHandle *funcHandles, uint32_t numFunctions)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| binHandle | 输入 | 算子二进制句柄，不能为空。 |
| funcHandles | 输出 | 核函数句柄数组。`numFunctions` 为 0 时可传 `NULL`，否则必须非空且至少能容纳 `numFunctions` 个元素。 |
| numFunctions | 输入 | `funcHandles` 数组的容量。实际写入数量为容量与二进制中核函数总数的较小值。可先调用 `aclrtBinaryGetFunctionCount` 查询总数。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 当 `numFunctions` 为 0 时，仍须传入有效的 `binHandle`。接口直接返回成功，不写入核函数句柄。

## 最小调用示例

- [`2_advanced_features/kernel/2_binary_enumerate_functions/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/kernel/2_binary_enumerate_functions/main.cpp#L47)
