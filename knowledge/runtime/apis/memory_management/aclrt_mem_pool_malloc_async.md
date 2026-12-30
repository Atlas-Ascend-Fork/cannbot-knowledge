---
type: API
title: aclrtMemPoolMallocAsync
description: "在指定 Stream 上从已创建的内存池异步申请指定大小的内存，返回地址供后续使用；试验特性。"
tags:
- task.lookup
- topic.implementation.memory_management
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-10_ordered_stream_memory_allocation.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt_memory_soma.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/common/log_inner.h
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_soma.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt_memory_soma.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:39:13Z"
platforms:
- a2
---
# aclrtMemPoolMallocAsync

## 功能说明

从内存池异步申请内存。试验特性。

## 函数原型

```c
aclError aclrtMemPoolMallocAsync(void **ptr, size_t size, aclrtMemPool memPool, aclrtStream stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| ptr | 输出 | 指向待分配内存地址的指针 |
| size | 输入 | 待分配的内存大小，单位为字节，必须大于 0 |
| memPool | 输入 | 内存池实例 |
| stream | 输入 | 指定执行申请的 Stream，不能为空，且须属于当前 Context |

## 返回值说明

返回 0 表示成功，其他值表示失败。`ptr`、`memPool` 或 `stream` 为空，或 `size` 为 0 时，返回 `ACL_ERROR_INVALID_PARAM`。

## 约束说明

- 本接口为试验特性，后续版本可能变更，不支持应用于生产环境中。
