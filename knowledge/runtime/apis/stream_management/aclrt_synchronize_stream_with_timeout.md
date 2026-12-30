---
type: API
title: aclrtSynchronizeStreamWithTimeout
description: "阻塞 Host 当前线程等待 Stream 完成。timeout 为 -1 时永久等待，正值以毫秒计，不接受 0。超时返回 Stream 同步超时错误。"
tags:
- task.lookup
- topic.implementation.synchronization
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/06_stream_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/stream.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/pkg_inc/runtime/rt_external_stream.h
  role: supporting
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:04:10Z'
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

# aclrtSynchronizeStreamWithTimeout

## 功能说明

阻塞 Host 侧当前线程直到指定 Stream 中的所有任务都完成。在 [aclrtSynchronizeStream](aclrt_synchronize_stream.md) 基础上支持设置超时时间，timeout=-1 时功能等同。

内部行为 （固定 commit `26da5db6` 源码结论）：

- 委托 `rtStreamSynchronizeWithTimeout(stream, timeout)` 到 RTS 层。ACL 层拒绝小于 -1 的值，RTS 层还会拒绝 0。
- 超时时 RTS 返回 ACL_ERROR_RT_STREAM_SYNC_TIMEOUT，ACL 层直接透传。

## 函数原型

```c
aclError aclrtSynchronizeStreamWithTimeout(aclrtStream stream, int32_t timeout)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输入 | 指定 Stream。 |
| timeout | 输入 | 超时时间（毫秒）。-1=永久等待；>0=具体超时值。 |

## 返回值说明

返回 0 表示成功，超时返回 ACL_ERROR_RT_STREAM_SYNC_TIMEOUT。

## 约束说明

- timeout 只能是 -1 或正整数，正值单位为毫秒。
- 不支持同步正在捕获的 Stream。通过超时参数和捕获状态检查后，带 `ACL_STREAM_PERSISTENT`、`ACL_STREAM_DEVICE_USE_ONLY` 或 `ACL_STREAM_CPU_SCHEDULE` 标志的 Stream 直接返回成功，不等待任务完成。
- IPV350 不支持。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`1_basic_features/stream/2_multi_stream/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/stream/2_multi_stream/main.cpp#L127)
- [`2_advanced_features/kernel/4_launch_blocking/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/kernel/4_launch_blocking/main.cpp#L147)
- [`6_scenarios/fault_tolerant_exec/0_model_task_fallback/model_task_fallback.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/6_scenarios/fault_tolerant_exec/0_model_task_fallback/model_task_fallback.cpp#L150)
