---
type: API
title: aclrtStreamAbort
description: "停止指定非空 Stream 上正在执行的任务，丢弃已下发但未执行的任务。不支持已绑定模型运行实例的 Stream。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_david.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/context/context.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T07:44:03Z'
platforms:
- '950'
- 'a3'
- 'a2'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtStreamAbort

## 功能说明

停止指定 Stream 上正在执行的任务，丢弃已下发但未执行的任务。本接口执行期间，该 Stream 上新下发的任务不再生效。

## 函数原型

```c
aclError aclrtStreamAbort(aclrtStream stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输入 | 显式传入待清除任务的 Stream 句柄，不能为 `NULL`。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 仅 950、A3、A2 支持。
- 不支持通过 `aclmdlRIBindStream` 绑定到模型运行实例的 Stream。950 还不支持使用 `ACL_STREAM_PERSISTENT` 创建的 Stream。
- 其他 Stream 若通过 `aclrtRecordEvent` 和 `aclrtStreamWaitEvent` 等方式依赖目标 Stream，可能会一直等待。此时需对卡住的 Stream 分别调用 `aclrtStreamAbort` 清除任务。
- 清除目标 Stream 上的任务期间，若调用 `aclrtSynchronizeStream`、`aclrtSynchronizeEvent` 等接口等待相关任务完成，同步等待接口会退出并返回 `ACL_ERROR_RT_STREAM_ABORT`。

## 最小调用示例

- [`1_basic_features/stream/1_stream_with_failure_mode/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/stream/1_stream_with_failure_mode/main.cpp#L121)
