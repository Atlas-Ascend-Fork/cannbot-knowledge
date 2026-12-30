---
type: API
title: aclrtStreamStop
description: "停止 Stream 正在执行的任务，保留尚未执行的任务；不支持默认流或已绑定模型的 Stream。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/context/context.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream_david.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/common/errcode_manage.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-01_aclError.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/dfx/fast_recover.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_david.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/13_exception_handling.md
  role: supporting
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:39:13Z"
platforms:
- '950'
- 'a3'
- 'a2'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtStreamStop

## 功能说明

停止指定 Stream 上正在执行的任务，不清理任务。与 [aclrtStreamAbort](aclrt_stream_abort.md) 不同，本接口不丢弃已下发未执行的任务。

## 函数原型

```c
aclError aclrtStreamStop(aclrtStream stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输入 | 指定待停止任务的 Stream。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 仅 950、A3、A2 支持。
- 不支持默认 Stream（stream=NULL）。
- 不支持已绑定模型运行实例的 Stream。
- 本接口成功返回后，若仍有未完成或待清理的任务，且该 Stream 支持 [aclrtStreamAbort](aclrt_stream_abort.md)，请先调用该接口清理任务并恢复 Stream，再同步或销毁。
- Ascend 950PR 和 950DT 不支持对 `ACL_STREAM_PERSISTENT` 类型的 Stream 调用 `aclrtStreamAbort`。
- [aclrtDestroyStream](aclrt_destroy_stream.md) 在等待回收时检测到 Stream 已停止且仍有待清理任务，可能返回 `ACL_ERROR_RT_STREAM_STOPPED`（107046）。
- 仅在遇错即停模式下，且满足 [aclrtDeviceTaskAbort](../exception_handling/aclrt_device_task_abort.md) 的其他约束时，才可考虑设备级清理。该接口为试验特性，不支持用于生产环境。它会影响当前进程在指定 Device 上的任务，不能依赖该接口恢复持久流。

## 最小调用示例

- [`1_basic_features/stream/1_stream_with_failure_mode/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/stream/1_stream_with_failure_mode/main.cpp#L95)
