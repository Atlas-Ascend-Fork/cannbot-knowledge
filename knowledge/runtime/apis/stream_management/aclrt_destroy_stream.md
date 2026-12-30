---
type: API
title: aclrtDestroyStream
description: "销毁通过 aclrtCreateStream 或 aclrtCreateStreamWithConfig 创建的 Stream。销毁前须先同步。"
tags:
- task.lookup
- topic.implementation.resource_lifecycle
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream_david.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_david.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/common/errcode_manage.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/error_codes/rt_error_codes.h
  role: supporting
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T03:37:43Z"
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

# aclrtDestroyStream

## 功能说明

销毁通过 [aclrtCreateStream](aclrt_create_stream.md) 或 [aclrtCreateStreamWithConfig](aclrt_create_stream_with_config.md) 创建的 Stream。若 Stream 上仍有未完成的任务，普通销毁会等待任务完成。

## 函数原型

```c
aclError aclrtDestroyStream(aclrtStream stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输入 | 待销毁的 Stream。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 销毁前须先调用 [aclrtSynchronizeStream](aclrt_synchronize_stream.md)，确保 Stream 中的任务均已完成。
- 需确保该 Stream 在当前 Context 下且其他接口未使用该 Stream。
- [aclrtStreamStop](aclrt_stream_stop.md) 成功后若仍有待清理任务，应先清理并恢复 Stream，再同步、销毁。支持 [aclrtStreamAbort](aclrt_stream_abort.md) 的 Stream 可调用该接口清理任务。Ascend 950PR 和 950DT 不支持对 `ACL_STREAM_PERSISTENT` 类型的 Stream 调用 `aclrtStreamAbort`。
- 普通销毁在等待回收时检测到 Stream 已停止且仍有待清理任务，可能返回 `ACL_ERROR_RT_STREAM_STOPPED`（107046）。

## 最小调用示例

- [`0_quickstart/0_hello_cann/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/0_hello_cann/main.cpp#L220)
- [`0_quickstart/4_custom_kernel_launch/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/4_custom_kernel_launch/main.cpp#L96)
- [`1_basic_features/device/0_device_normal/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/device/0_device_normal/main.cpp#L141)

## 配套 API 与常见组合

- [aclrtCreateStream](aclrt_create_stream.md)——与创建配对；每个显式创建的 Stream 都应在资源回收阶段销毁
- [aclrtDestroyStreamForce](aclrt_destroy_stream_force.md)——需要不等待未完成任务立即释放时，用强制销毁替代
- [aclrtSynchronizeStream](aclrt_synchronize_stream.md)——销毁前同步 Stream，检查任务执行结果
