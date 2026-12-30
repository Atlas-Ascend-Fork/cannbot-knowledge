---
type: API
title: aclrtMemPoolTrimTo
description: "按 minBytesToKeep 指定的保留目标释放池中空闲物理内存，需要有效的当前 Context。优先于 RELEASE_THRESHOLD 设置。试验特性。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_soma.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_soma.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/soma/soma.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_soma.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/soma/stream_mem_pool.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt_memory_soma.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:04:10Z'
platforms:
- a2
---
# aclrtMemPoolTrimTo

## 功能说明

收缩内存池，释放空闲物理内存。试验特性。

## 函数原型

```c
aclError aclrtMemPoolTrimTo(aclrtMemPool memPool, size_t minBytesToKeep)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| memPool | 输入 | 内存池实例 |
| minBytesToKeep | 输入 | 收缩时希望保留的物理内存大小，单位 Byte。仅释放未使用的物理内存 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 本接口为试验特性，后续版本可能变更，不支持应用于生产环境中。
- 调用时，当前 Context 必须有效。
- 优先级高于 [aclrtMemPoolSetAttr](aclrt_mem_pool_set_attr.md) 设置的 RELEASE_THRESHOLD
