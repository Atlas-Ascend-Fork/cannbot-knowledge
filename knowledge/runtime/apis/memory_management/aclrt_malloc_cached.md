---
type: API
title: aclrtMallocCached
description: "在 Device 上申请支持 Cache 缓存的线性内存，分配策略须单选，不支持 P2P 策略。"
tags:
- task.lookup
- topic.implementation.memory_management
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-01_device_memory_malloc_and_free.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-02_Enumerations.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_standard_soc.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_mem.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_base.hpp
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:23:35Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclrtMallocCached

## 功能说明

在 Device 上申请指定大小的线性内存，与 [aclrtMalloc](aclrt_malloc.md) 申请的内存等价，均支持 Cache 缓存。

## 函数原型

```c
aclError aclrtMallocCached(void **devPtr, size_t size, aclrtMemMallocPolicy policy)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| devPtr | 输出 | Device 上已分配内存的指针的指针 |
| size | 输入 | 申请内存的大小，单位 Byte，不能为 0 |
| policy | 输入 | 根据目标产品的支持情况，从 `ACL_MEM_MALLOC_HUGE_FIRST`、`ACL_MEM_MALLOC_HUGE_ONLY`、`ACL_MEM_MALLOC_NORMAL_ONLY`、`ACL_MEM_MALLOC_HUGE1G_ONLY` 中选择一项。 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 不支持 P2P 分配策略，也不支持按位或组合策略。不要依赖越界值的选页行为。
- 310B、310P 和早期 910 产品不支持 `ACL_MEM_MALLOC_HUGE1G_ONLY`。
- Hisilicon5162A 仅支持 `ACL_MEM_MALLOC_NORMAL_ONLY`。
