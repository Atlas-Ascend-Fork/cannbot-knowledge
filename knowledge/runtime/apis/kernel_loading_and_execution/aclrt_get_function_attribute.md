---
type: API
title: aclrtGetFunctionAttribute
description: 通过核函数句柄或符号查询核函数类型、Cube Core 与 Vector Core 的比例或调度模式。Ascend 950PR、950DT 不支持 ACL_FUNC_ATTR_KERNEL_RATIO。
tags:
- task.lookup
- topic.implementation.kernel_launch
- topic.implementation.resource_query
- topic.implementation.api_layer.c_api
status: stable
sources:
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/14_Kernel_loading_and_execution.md
    role: primary
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-02_Enumerations.md
    role: supporting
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
updated_at: '2026-12-24T07:05:53Z'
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

# aclrtGetFunctionAttribute

## 功能说明

仅支持查询算子二进制文件中的核函数属性。

## 函数原型

```c
aclError aclrtGetFunctionAttribute(const void *func, aclrtFuncAttribute attrType, int64_t *attrValue)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| func | 输入 | 核函数指针。可传入 `aclrtFuncHandle` 类型的句柄，或在混合编译场景下传入 `__global__` 声明的核函数名。 |
| attrType | 输入 | 要查询的核函数属性，类型为 `aclrtFuncAttribute`，取值见下表。 |
| attrValue | 输出 | 接收属性值的指针。查询比例时，按两个 `uint16_t` 读取输出的前 4 个字节，下标 0 对应 Vector Core，下标 1 对应 Cube Core。 |

| 属性 | 值 | 说明 |
| --- | --- | --- |
| `ACL_FUNC_ATTR_KERNEL_TYPE` | 1 | 核函数类型，取值见 `aclrtKernelType`。 |
| `ACL_FUNC_ATTR_KERNEL_RATIO` | 2 | 核函数执行时所需的 Cube Core 与 Vector Core 的比例。 |
| `ACL_FUNC_ATTR_KERNEL_SCHED_MODE` | 3 | 核函数调度模式，`0` 表示普通调度，`1` 表示 batch 调度。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 仅在使用 Ascend C 开发自定义算子并通过毕昇编译器混合编译 Host 和 Device 代码时，可直接传入核函数符号（如 `myKernel`）。`func` 不接受名称字符串。
- `ACL_FUNC_ATTR_KERNEL_RATIO` 仅支持 Atlas A3 系列、Atlas A2 系列和 Atlas 推理系列产品（310P）。Ascend 950PR、950DT、Atlas 200I/500 A2 推理产品（310B）及 Atlas 训练系列产品（910）不支持该属性。
- 查询 `ACL_FUNC_ATTR_KERNEL_RATIO` 时，不支持传入注册 AI CPU 算子后获取的核函数句柄。

## 最小调用示例

- [`2_advanced_features/kernel/5_fdtd_stencil/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/kernel/5_fdtd_stencil/main.cpp#L46)
