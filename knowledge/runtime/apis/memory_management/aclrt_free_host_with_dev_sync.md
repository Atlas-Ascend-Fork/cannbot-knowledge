---
type: API
title: aclrtFreeHostWithDevSync
description: 释放 Host 内存，内部会执行隐式 Device 同步。
tags:
- task.lookup
- topic.implementation.memory_management
- topic.implementation.synchronization
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-02_host_memory_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_host_memory.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_host_memory.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:39:40Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---
# aclrtFreeHostWithDevSync

## 功能说明

释放 Host 内存，内部会执行隐式 Device 同步。

## 函数原型

```c
aclError aclrtFreeHostWithDevSync(void *hostPtr)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| hostPtr | 输入 | 待释放的 Host 内存指针 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 仅用于释放通过 [aclrtMallocHost](aclrt_malloc_host.md) 或 [aclrtMallocHostWithCfg](aclrt_malloc_host_with_cfg.md) 申请的 Host 内存。
- 内部先执行 Device 同步，同步失败时返回错误，不执行后续内存释放。
