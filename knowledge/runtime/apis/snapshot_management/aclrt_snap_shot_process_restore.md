---
type: API
title: aclrtSnapShotProcessRestore
description: "从最后一次备份点恢复目标进程的 Device 资源，支持本进程和跨进程快照恢复。试验特性。"
tags:
- task.lookup
- topic.checkpointing
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/21_snapshot_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-04_Structs.md
  role: constraint
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-01_aclError.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/snapshot.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_snapshot.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/snapshot/snapshot_socket.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/snapshot/api_impl_snapshot.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/snapshot/snapshot_process_helper.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/device/raw_device.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T03:07:57Z"
platforms:
- '950'
- a3
- a2
---

# aclrtSnapShotProcessRestore

## 功能说明

从最后一次备份点恢复目标进程的 Device 资源。调用前，目标进程须处于 `BACKED_UP` 状态。恢复成功后，状态变为 `LOCKED`。

## 函数原型

```c
aclError aclrtSnapShotProcessRestore(int pid, aclrtSnapShotRestoreArgs *args)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| pid | 输入 | 目标进程 ID，必须大于 0。可指定本进程或满足跨进程调用约束的其他进程 |
| args | 输入 | 传入 `NULL` 时使用原有 Runtime 恢复流程。传入非空指针时使用驱动的 Device 内存快照流程，要求驱动支持该能力 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 本接口为试验特性，后续版本可能变更，不支持应用于生产环境中。
- Ascend 950 系列中，950PR 支持，950DT 不支持。
- 恢复时须使用与备份时相同的 Device ID。恢复前请确保该 Device 未被其他进程占用。
- `args` 非空时，`restoreFlags` 取 0 或 1，分别表示不包含或包含可选内存。`reserved` 初始化为 0。
- `args` 非空时，先检查驱动是否支持 Device 内存快照，再检查备份版本信息。Runtime 使用的 HAL API 版本和驱动 API 版本须分别与备份时一致。备份版本信息无效或版本不匹配时，返回 `ACL_ERROR_SNAPSHOT_RESTORE_FAILED`（507909）。版本查询失败时，返回对应错误。
- `args` 为 `NULL` 时，不执行上述 Device 内存快照能力和版本一致性检查。
- 恢复过程中若资源处理或回调失败，目标进程进入 `FAILED` 状态，此时应终止该进程。

## 跨进程调用约束

- 双方须在同一台 Linux Host 上，调用方须能看到目标 PID 并访问服务套接字。目标进程须已初始化 Runtime 并启动快照服务。
- 双方有效用户须相同，或调用方为 root。目标用户家目录下的 `.cann_snapshot`（`0700`）及其中的 `<pid>.sock`（`0600`）须归目标用户所有，双方须通过身份校验。
- 目标进程的 `RT_SNAPSHOT` 线程执行操作。客户端发送请求和服务端收发报文的单次超时为 5 秒。客户端同步等待结果，无固定超时，断开连接不会取消已开始的操作。
