---
type: API
title: aclrtKernelArgsInitByUserMem
description: "使用调用方提供的 Host 内存初始化核函数参数列表，需分别查询并申请句柄区和参数数据区。"
tags:
- task.lookup
- topic.implementation.kernel_launch
- topic.implementation.resource_lifecycle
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
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_kernel_args.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/program.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/elf.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/kernel/elf.hpp
    role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:23:35Z'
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

# aclrtKernelArgsInitByUserMem

## 功能说明

根据核函数句柄初始化参数列表。调用方分别申请并管理句柄区和参数数据区的 Host 内存。

## 函数原型

```c
aclError aclrtKernelArgsInitByUserMem(aclrtFuncHandle funcHandle, aclrtArgsHandle argsHandle, void *userHostMem, size_t actualArgsSize)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| funcHandle | 输入 | 核函数句柄。 |
| argsHandle | 输出 | 传入按 [aclrtKernelArgsGetHandleMemSize](aclrt_kernel_args_get_handle_mem_size.md) 查询结果申请的 Host 内存地址，接口在该地址初始化参数列表句柄。 |
| userHostMem | 输入 | 按 [aclrtKernelArgsGetMemSize](aclrt_kernel_args_get_mem_size.md) 查询结果申请的 Host 参数数据区地址。 |
| actualArgsSize | 输入 | `aclrtKernelArgsGetMemSize` 返回的参数数据区大小，单位 Byte，须大于 0。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

建议按核函数所需的参数个数追加参数。CPU 核函数的校验上限为 128 个，非 CPU 核函数的上限由核函数元数据确定。
