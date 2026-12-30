---
type: API
title: aclrtAllocatorCreateDesc
description: 创建aclrtAllocatorDesc类型的数据，表示Allocator描述信息，主要用于注册回调函数。
tags:
- task.lookup
- topic.implementation.memory_management
- topic.implementation.resource_lifecycle
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-03_Operation_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt_allocator.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/allocator.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_base_rt.h
  role: supporting
source_headers:
- include/external/acl/acl_rt_allocator.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclrtAllocatorCreateDesc

## 功能说明

创建aclrtAllocatorDesc类型的数据，表示Allocator描述信息，主要用于注册回调函数。

## 函数原型

```c
aclrtAllocatorDesc aclrtAllocatorCreateDesc()
```

## 参数说明

无

## 返回值说明

- 成功时返回 `aclrtAllocatorDesc` 类型的句柄。
- 返回NULL，表示失败。

## 最小调用示例

- [`3_memory_advanced/allocator/0_custom_allocator/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/3_memory_advanced/allocator/0_custom_allocator/main.cpp#L93)
