---
type: API
title: aclrtMemManagedPrefetchBatchAsync
description: "在指定 Stream 上批量异步预取 UVM 内存，按索引分组指定目标位置。预留接口，暂不支持。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error_uvm.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_uvm.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-22T08:46:13Z"
platforms: []
---
# aclrtMemManagedPrefetchBatchAsync

## 功能说明

预留接口，暂不支持。

在指定 Stream 上批量异步预取 UVM 内存，按索引分组指定目标位置。

## 函数原型

```c
aclError aclrtMemManagedPrefetchBatchAsync(const void** ptrs, size_t* sizes, size_t count, aclrtMemManagedLocation* prefetchLocs, size_t* prefetchLocIdxs, size_t numPrefetchLocs, uint64_t flags, aclrtStream stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| ptrs | 输入 | 待预取的 UVM 内存地址数组 |
| sizes | 输入 | 各段预取长度，单位为字节 |
| count | 输入 | `ptrs` 和 `sizes` 的共同长度，须大于 0 |
| prefetchLocs | 输入 | 物理内存位置数组 |
| prefetchLocIdxs | 输入 | 每个目标位置对应的起始下标数组 |
| numPrefetchLocs | 输入 | `prefetchLocs` 和 `prefetchLocIdxs` 的共同长度，须大于 0 且不超过 `count` |
| flags | 输入 | 预留，固定配置为 0 |
| stream | 输入 | 指定执行预取任务的 Stream |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 内存须由 [aclrtMemAllocManaged](aclrt_mem_alloc_managed.md) 分配。
- `prefetchLocIdxs` 的首项为 0，后续各项严格递增且小于 `count`。每组从对应下标开始，到下一组起点之前结束，最后一组到 `count - 1`。
- 返回成功仅表示预取任务已下发，需通过 [aclrtSynchronizeStream](../stream_management/aclrt_synchronize_stream.md) 等同步接口确认任务完成。
