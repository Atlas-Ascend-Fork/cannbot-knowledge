---
type: API
title: aclrtSnapShotProcessLock
description: "锁定目标进程，阻塞部分 Runtime 接口调用，为本进程或跨进程快照备份做准备。试验特性。"
tags:
- task.lookup
- topic.checkpointing
- topic.implementation.synchronization
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/21_snapshot_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/snapshot.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/snapshot/snapshot_socket.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/snapshot/api_impl_snapshot.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/common/global_state_manager.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-22T08:46:56Z'
platforms:
- '950'
- a3
- a2
---

# aclrtSnapShotProcessLock

## 功能说明

锁定目标进程，使其快照状态从 `RUNNING` 变为 `LOCKED`。锁定期间，部分 Runtime 接口调用会阻塞，包括设置或释放 Device，申请、释放或拷贝内存，创建或销毁 Context、Stream、Event、Notify 等资源，以及下发部分任务。

## 函数原型

```c
aclError aclrtSnapShotProcessLock(int pid, void* reserve)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| pid | 输入 | 目标进程 ID，必须大于 0。可指定本进程或满足跨进程调用约束的其他进程 |
| reserve | 输入 | 预留参数，必须传 `NULL` |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 本接口为试验特性，后续版本可能变更，不支持应用于生产环境中。
- Ascend 950 系列中，950PR 支持，950DT 不支持。

## 跨进程调用约束

- 双方须在同一台 Linux Host 上，调用方须能看到目标 PID 并访问服务套接字。目标进程须已初始化 Runtime 并启动快照服务。
- 双方有效用户须相同，或调用方为 root。目标用户家目录下的 `.cann_snapshot`（`0700`）及其中的 `<pid>.sock`（`0600`）须归目标用户所有，双方须通过身份校验。
- 目标进程的 `RT_SNAPSHOT` 线程执行操作。客户端发送请求和服务端收发报文的单次超时为 5 秒。客户端同步等待结果，无固定超时，断开连接不会取消已开始的操作。
