---
type: API
title: aclrtFunctionGetParamInfo
description: 根据索引查询核函数参数的偏移和大小。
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
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_standard_soc.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_handle_guard.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_kernel_func.cc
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

# aclrtFunctionGetParamInfo

## 功能说明

根据索引查询核函数参数的偏移和大小。

- 委托 `rtFunctionGetParamInfo(func, paramIndex, paramOffset, paramSize)` 到 RTS 层。
## 函数原型

```c
aclError aclrtFunctionGetParamInfo(const void *func, size_t paramIndex, size_t *paramOffset, size_t *paramSize)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| func | 输入 | 可传 `aclrtFuncHandle` 句柄。用毕昇编译器混合编译 Ascend C 自定义算子的 Host 和 Device 代码时，也可传 `__global__` 声明的核函数名（如 `myKernel`）。 |
| paramIndex | 输入 | 参数索引，范围为 `[0, paramCount)`。可用 [aclrtFunctionGetParamCount](aclrt_function_get_param_count.md) 查询参数个数。 |
| paramOffset | 输出 | 参数在数据区中的偏移（Byte）。可为NULL。 |
| paramSize | 输出 | 参数大小（Byte）。可为NULL。paramOffset和paramSize不能同时为NULL。 |

## 返回值说明

返回0表示成功，其他值表示失败。

## 约束说明

当前实现不支持 AI CPU 核函数。核函数须包含参数信息。
