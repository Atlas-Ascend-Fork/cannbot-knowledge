---
type: API
title: aclrtHostUnregister
description: "C++ 模板使用注册时的 Host 地址取消内存注册，与 aclrtHostRegister 或 aclrtHostRegisterV2 配对。"
tags:
- task.lookup
- topic.implementation.memory_management
- topic.implementation.api_layer.cpp_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/26_cpp_extension_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt_api.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-02_host_memory_management.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_host_memory.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt_api.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:39:40Z'
platforms:
- '950'
- a3
- a2
---

# aclrtHostUnregister

## 功能说明

取消 Host 内存注册，与 [aclrtHostRegister](aclrt_host_register.md) 或 [aclrtHostRegisterV2](../memory_management/aclrt_host_register_v2.md) 配对使用。本接口仅适用于 C++ 程序，内部调用 C 接口 [aclrtHostUnregister](../memory_management/aclrt_host_unregister.md)。

## 函数原型

```cpp
template <typename T>
aclError aclrtHostUnregister(T *ptr)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| ptr | 输入 | 注册时传入的 Host 内存起始地址，不能使用映射后的 Device 地址。 |

## 返回值说明

返回0表示成功，返回其他值表示失败，请参见aclError。
