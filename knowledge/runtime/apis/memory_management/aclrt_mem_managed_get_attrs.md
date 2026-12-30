---
type: API
title: aclrtMemManagedGetAttrs
description: "一次查询同一 UVM 内存范围的多个策略属性值。预留接口，暂不支持。"
tags:
- task.lookup
- topic.implementation.resource_query
- topic.implementation.memory_management
- topic.implementation.api_layer.c_api
status: draft
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-05_unified_addressing.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_mem.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-22T08:46:13Z"
platforms: []
---
# aclrtMemManagedGetAttrs

## 功能说明

预留接口，暂不支持。

一次查询同一 UVM 内存范围的多个策略属性值。

## 函数原型

```c
aclError aclrtMemManagedGetAttrs(aclrtMemManagedRangeAttribute *attributes, size_t numAttributes, const void *ptr, size_t size, void **data, size_t *dataSizes)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| attributes | 输入 | 待查询的属性数组 |
| numAttributes | 输入 | 待查询的属性个数 |
| ptr | 输入 | UVM 内存首地址 |
| size | 输入 | 待查询的内存大小，单位为字节，须大于 0  |
| data | 输出 | 各属性对应的结果缓冲区指针数组 |
| dataSizes | 输入 | 各结果缓冲区的大小组成的数组，单位为字节 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 内存须由 [aclrtMemAllocManaged](aclrt_mem_alloc_managed.md) 分配。
- 单属性查询见 [aclrtMemManagedGetAttr](aclrt_mem_managed_get_attr.md)。
