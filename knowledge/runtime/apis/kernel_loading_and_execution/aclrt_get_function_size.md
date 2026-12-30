---
type: API
title: aclrtGetFunctionSize
description: 查询核函数在 AI Core、Cube Core 或 Vector Core 上的代码段大小，单位为字节。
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
updated_at: '2026-12-22T08:45:33Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310p'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtGetFunctionSize

## 功能说明

获取核函数代码段的大小。

## 函数原型

```c
aclError aclrtGetFunctionSize(const void *func, size_t *aicSize, size_t *aivSize)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| func | 输入 | 核函数指针。可传入 `aclrtFuncHandle` 类型的句柄，或在混合编译场景下传入 `__global__` 声明的核函数名。 |
| aicSize | 输出 | AI Core 或 Cube Core 上的代码段大小（Byte）。仅在 Vector Core 上执行时为 0。 |
| aivSize | 输出 | Vector Core 上的代码段大小（Byte）。仅在 AI Core 或 Cube Core 上执行时为 0。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

仅在使用 Ascend C 开发自定义算子并通过毕昇编译器混合编译 Host 和 Device 代码时，可直接传入核函数符号（如 `myKernel`）。`func` 不接受名称字符串。

不支持传入注册 AI CPU 算子后获取的核函数句柄。 `aicSize` 和 `aivSize` 两个输出指针都不能为空。

## 最小调用示例

- [`2_advanced_features/kernel/7_binary_introspection/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/kernel/7_binary_introspection/main.cpp#L112)
