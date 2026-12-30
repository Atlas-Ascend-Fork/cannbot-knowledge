---
type: API
title: aclGetDataBufferSize
description: 以 uint32_t 返回 aclDataBuffer 记录的字节数。CANN 8.5.0 起已废弃，请使用返回 size_t 的 aclGetDataBufferSizeV2。
tags:
- task.lookup
- topic.implementation.resource_query
- topic.memory
- topic.implementation.api_layer.c_api
- topic.quality.compatibility.deprecation
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-03_Operation_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_base_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/data_buffer.cpp
  role: implementation
source_headers:
- include/external/acl/acl_base_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-22T08:45:48Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclGetDataBufferSize

## 功能说明

获取 `aclDataBuffer` 中数据的内存大小，单位为 Byte。

本接口自 CANN 8.5.0 起已废弃，请使用 [aclGetDataBufferSizeV2](acl_get_data_buffer_size_v2.md)。

## 函数原型

```c
uint32_t aclGetDataBufferSize(const aclDataBuffer *dataBuffer)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | :---: | --- |
| dataBuffer | 输入 | 通过 [aclCreateDataBuffer](acl_create_data_buffer.md) 创建的 `aclDataBuffer` 指针。 |

## 返回值说明

以 `uint32_t` 返回数据的字节数。
