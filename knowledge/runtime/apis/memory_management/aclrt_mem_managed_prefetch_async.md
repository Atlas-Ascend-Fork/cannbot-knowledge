---
type: API
title: aclrtMemManagedPrefetchAsync
description: "在指定 Stream 上异步预取单段 UVM 内存到指定位置。预留接口，暂不支持。"
tags:
- task.lookup
- topic.implementation.memory_management
- topic.data_movement
- topic.implementation.api_layer.c_api
status: draft
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-05_unified_addressing.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_uvm.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-22T08:46:13Z"
platforms: []
---
# aclrtMemManagedPrefetchAsync

## 功能说明

预留接口，暂不支持。

在指定 Stream 上异步预取单段 UVM 内存到指定位置。

## 函数原型

```c
aclError aclrtMemManagedPrefetchAsync(const void* ptr, size_t size, aclrtMemManagedLocation location, uint32_t flags, aclrtStream stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| ptr | 输入 | 待预取的 UVM 内存地址 |
| size | 输入 | 预取长度，单位为字节，须大于 0  |
| location | 输入 | 目标物理内存位置，包含 `type` 和 `id` |
| flags | 输入 | 预留，固定配置为 0 |
| stream | 输入 | 指定执行预取任务的 Stream |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 内存须由 [aclrtMemAllocManaged](aclrt_mem_alloc_managed.md) 分配。
- 返回成功仅表示预取任务已下发，需通过 [aclrtSynchronizeStream](../stream_management/aclrt_synchronize_stream.md) 等同步接口确认任务完成。
