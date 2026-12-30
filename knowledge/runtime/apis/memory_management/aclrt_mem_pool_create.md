---
type: API
title: aclrtMemPoolCreate
description: "按配置创建内存池，供后续池内申请与复用；仅 Atlas A2 系列支持，属于不用于生产环境的试验特性。"
tags:
- task.lookup
- topic.implementation.memory_management
- topic.implementation.resource_lifecycle
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-10_ordered_stream_memory_allocation.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt_memory_soma.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_soma.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/soma/soma.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-04_Structs.md
  role: supporting
source_headers:
- include/external/acl/acl_rt_memory_soma.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- a2
---
# aclrtMemPoolCreate

## 功能说明

创建内存池。试验特性。

- aclrtMemPoolCreateImpl 调用 rtMemPoolCreate 创建。

## 函数原型

```c
aclError aclrtMemPoolCreate(aclrtMemPool *memPool, const aclrtMemPoolProps *poolProps)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| memPool | 输出 | 接收内存池句柄的非空指针 |
| poolProps | 输入 | 非空的内存池配置指针。allocType 仅支持 `ACL_MEM_ALLOCATION_TYPE_PINNED`，location.type 仅支持 `ACL_MEM_LOCATION_TYPE_DEVICE`，reserved 的所有字节必须为 0。maxSize 的单位为 Byte |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 仅 Atlas A2 系列支持，调用时需有有效的当前 Context。
- 本接口为试验特性，后续版本可能变更，不支持应用于生产环境中。
