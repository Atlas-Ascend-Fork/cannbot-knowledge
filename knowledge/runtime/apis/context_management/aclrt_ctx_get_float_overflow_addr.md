---
type: API
title: aclrtCtxGetFloatOverflowAddr
description: "获取当前 Context 中保存溢出标记的 Device 地址，作为 Workspace 参数传给 AI Core 算子。"
tags:
- task.lookup
- topic.implementation.resource_query
- topic.precision
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/05_context_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/context.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/context/context.cc
  role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtCtxGetFloatOverflowAddr

## 功能说明

获取当前 Context 中保存溢出标记的 Device 内存地址，该地址需作为 Workspace 参数传递给 AI Core 算子。

- 委托 `rtsCtxGetFloatOverflowAddr(overflowAddr)` 到 RTS 层；返回的地址由 RTS 在当前 Context 的 Device 内存空间中分配维护。

## 函数原型

```c
aclError aclrtCtxGetFloatOverflowAddr(void **overflowAddr)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| overflowAddr | 输出 | 保存溢出标记的 Device 内存地址。输出参数 `overflowAddr` 不能为空。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 当前线程需有有效 Context。
- IPV350 不支持。
