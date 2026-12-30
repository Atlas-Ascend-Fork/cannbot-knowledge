---
type: API
title: aclrtMemAllocManaged
description: "C++ 模板申请统一虚拟内存（UVM），返回类型化指针。预留接口，暂不支持。"
tags:
- task.lookup
- topic.implementation.memory_management
- topic.implementation.api_layer.cpp_api
status: draft
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/26_cpp_extension_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt_api.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-05_unified_addressing.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_uvm.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt_api.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-22T09:18:48Z"
platforms: []
---

# aclrtMemAllocManaged

## 功能说明

预留接口，暂不支持。

申请统一虚拟内存（UVM），分配大小按 2 MB 向上对齐。本模板调用同名 [C 接口 aclrtMemAllocManaged](../memory_management/aclrt_mem_alloc_managed.md)。

## 函数原型

```cpp
template <typename T>
aclError aclrtMemAllocManaged(T **devPtr, size_t size, uint32_t flags = ACL_RT_MEM_ATTACH_GLOBAL)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| devPtr | 输出 | 通过 `*devPtr` 返回分配的 UVM 内存地址 |
| size | 输入 | 申请大小，单位为字节，不能为 0 |
| flags | 输入 | 默认为 `ACL_RT_MEM_ATTACH_GLOBAL`（1），仅允许该值 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 释放时使用 [aclrtFree](../memory_management/aclrt_free.md)。
