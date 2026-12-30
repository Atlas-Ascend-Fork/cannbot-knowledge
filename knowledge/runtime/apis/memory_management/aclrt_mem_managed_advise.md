---
type: API
title: aclrtMemManagedAdvise
description: "设置或取消统一虚拟内存（UVM）的策略属性。预留接口，暂不支持。"
tags:
- task.lookup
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
# aclrtMemManagedAdvise

## 功能说明

预留接口，暂不支持。

设置或取消统一虚拟内存（UVM）的策略属性。

## 函数原型

```c
aclError aclrtMemManagedAdvise(const void *const ptr, uint64_t size, aclrtMemManagedAdviseType advise, aclrtMemManagedLocation location)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| ptr | 输入 | UVM 内存地址 |
| size | 输入 | 内存大小，单位为字节，须大于 0  |
| advise | 输入 | 要设置或取消的策略属性 |
| location | 输入 | 物理内存位置，包含 `type` 和 `id` |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 内存须由 [aclrtMemAllocManaged](aclrt_mem_alloc_managed.md) 分配。
