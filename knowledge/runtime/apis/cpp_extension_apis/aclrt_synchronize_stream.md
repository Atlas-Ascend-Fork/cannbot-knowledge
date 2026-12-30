---
type: API
title: aclrtSynchronizeStream
description: "C++ 带 timeout 的 Stream 同步封装，调用 aclrtSynchronizeStreamWithTimeout；-1 永久等待，正值为毫秒超时。"
tags:
- task.lookup
- topic.implementation.synchronization
- topic.implementation.api_layer.cpp_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/26_cpp_extension_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt_api.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/06_stream_management.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/stream.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt_api.h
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

# aclrtSynchronizeStream

## 功能说明

阻塞 Host 当前线程，等待指定 Stream 的任务完成。本接口仅适用于 C++ 程序，内部调用 C 接口 [aclrtSynchronizeStreamWithTimeout](../stream_management/aclrt_synchronize_stream_with_timeout.md)。

## 函数原型

```cpp
aclError aclrtSynchronizeStream(aclrtStream stream, int32_t timeout)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输入 | 指定需要完成所有任务的Stream。类型定义请参见aclrtStream。 |
| timeout | 输入 | 超时时间，单位为毫秒。`-1` 表示永久等待，指定时长时须传正整数，不能传 `0`。 |

## 返回值说明

返回0表示成功，返回其他值表示失败，请参见aclError。

## 约束说明

- 不支持同步正在捕获的 Stream。通过超时参数和捕获状态检查后，带 `ACL_STREAM_PERSISTENT`、`ACL_STREAM_DEVICE_USE_ONLY` 或 `ACL_STREAM_CPU_SCHEDULE` 标志的 Stream 直接返回成功，不等待任务完成。
