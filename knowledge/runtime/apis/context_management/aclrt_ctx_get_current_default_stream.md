---
type: API
title: aclrtCtxGetCurrentDefaultStream
description: "获取当前 Context 的默认 Stream。未绑定 Context 时，Runtime 在满足条件时可尝试设置已配置的默认 Device。"
tags:
- task.lookup
- topic.implementation.resource_query
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/05_context_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/context.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_context.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/inc/api_impl.hpp
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/runtime.cc
  role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:39:40Z'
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

# aclrtCtxGetCurrentDefaultStream

## 功能说明

获取当前 Context 上的默认 Stream。默认 Stream 在 [aclrtSetDevice](../device_management/aclrt_set_device.md) 或 [aclrtCreateContext](aclrt_create_context.md) 时隐式创建。

## 函数原型

```c
aclError aclrtCtxGetCurrentDefaultStream(aclrtStream *stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输出 | 获取到的默认 Stream。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 当前线程未绑定 Context 时，在非异构场景下，若已配置默认 Device 且设备可用，Runtime 可尝试设置默认 Device。最终无法取得有效 Context 时，接口返回错误。
- IPV350 不支持默认 Stream。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`1_basic_features/context/0_context_query/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/context/0_context_query/main.cpp#L69)
