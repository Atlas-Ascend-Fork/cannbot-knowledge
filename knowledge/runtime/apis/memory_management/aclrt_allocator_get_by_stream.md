---
type: API
title: aclrtAllocatorGetByStream
description: "按注册时的 Stream 查询自定义 Allocator，返回描述符、对象及分配、释放、建议地址分配和取地址回调。"
tags:
- task.lookup
- topic.implementation.resource_query
- topic.implementation.memory_management
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-08_custom_memory_allocator.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt_allocator.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/allocator.cpp
  role: implementation
source_headers:
- include/external/acl/acl_rt_allocator.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
- a3
- a2
- '310p'
- '910'
---
# aclrtAllocatorGetByStream

## 功能说明

根据 Stream 查询用户注册的 Allocator 信息。

## 函数原型

```c
aclError aclrtAllocatorGetByStream(aclrtStream stream, aclrtAllocatorDesc *allocatorDesc, aclrtAllocator *allocator, aclrtAllocatorAllocFunc *allocFunc, aclrtAllocatorFreeFunc *freeFunc, aclrtAllocatorAllocAdviseFunc *allocAdviseFunc, aclrtAllocatorGetAddrFromBlockFunc *getAddrFromBlockFunc)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输入 | 注册 Allocator 时使用的非空 Stream。 |
| allocatorDesc | 输出 | Allocator 描述符的输出指针，不能为空。 |
| allocator | 输出 | 用户提供的 Allocator 对象指针 |
| allocFunc | 输出 | 申请内存 block 的回调函数 |
| freeFunc | 输出 | 释放内存 block 的回调函数 |
| allocAdviseFunc | 输出 | 根据建议地址申请 block 的回调函数 |
| getAddrFromBlockFunc | 输出 | 从 block 获取 Device 地址的回调函数 |

除 `allocatorDesc` 外，其余输出参数可按需传 NULL。

## 返回值说明

返回 0 表示成功，其他值表示失败。Stream 未注册 Allocator 时返回 `ACL_ERROR_INVALID_PARAM`。

## 最小调用示例

- [`3_memory_advanced/allocator/0_custom_allocator/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/3_memory_advanced/allocator/0_custom_allocator/main.cpp#L107)
