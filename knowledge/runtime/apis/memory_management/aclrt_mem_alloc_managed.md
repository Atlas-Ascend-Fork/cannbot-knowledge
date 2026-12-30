---
type: API
title: aclrtMemAllocManaged
description: "申请统一虚拟内存（UVM），分配大小按 2 MB 向上对齐。预留接口，暂不支持。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_uvm.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-22T08:46:13Z"
platforms: []
---
# aclrtMemAllocManaged

## 功能说明

预留接口，暂不支持。

申请统一虚拟内存（UVM），分配大小按 2 MB 向上对齐。

## 函数原型

```c
aclError aclrtMemAllocManaged(void **ptr, uint64_t size, uint32_t flag)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| ptr | 输出 | 通过 `*ptr` 返回分配的 UVM 内存地址 |
| size | 输入 | 申请大小，单位为字节，不能为 0 |
| flag | 输入 | 内存标识，取值为 `ACL_RT_MEM_ATTACH_GLOBAL`（1），表示 Host 和 Device 均可访问 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 释放时使用 [aclrtFree](aclrt_free.md)。
