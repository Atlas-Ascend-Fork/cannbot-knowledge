---
type: API
title: aclrtCreateStream
description: "C++ Stream 创建封装，按 priority 和 flag 调用 aclrtCreateStreamWithConfig。优先级取值为 0 至 7，数值越小优先级越高。"
tags:
- task.lookup
- topic.implementation.resource_lifecycle
- topic.implementation.api_layer.cpp_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/26_cpp_extension_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt_api.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/stream.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt_api.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T10:29:11Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclrtCreateStream

## 功能说明

在当前进程或线程中创建 Stream。本接口仅适用于 C++ 程序，内部调用 [aclrtCreateStreamWithConfig](../stream_management/aclrt_create_stream_with_config.md)。

## 函数原型

```cpp
aclError aclrtCreateStream(aclrtStream *stream, uint32_t priority, uint32_t flag)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输出 | Stream的指针。类型定义请参见aclrtStream。 |
| priority | 输入 | 优先级，取值为 0 至 7。0 的优先级最高，7 的优先级最低。 |
| flag | 输入 | Stream 标志，取值和产品限制见 `aclrtCreateStreamWithConfig`。 |

## 返回值说明

返回0表示成功，返回其他值表示失败，请参见aclError。
