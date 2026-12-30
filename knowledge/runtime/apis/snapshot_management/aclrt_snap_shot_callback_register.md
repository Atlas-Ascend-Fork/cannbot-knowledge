---
type: API
title: aclrtSnapShotCallbackRegister
description: 注册快照操作回调函数，在快照不同阶段被调用。试验特性。
tags:
- task.lookup
- topic.checkpointing
- topic.implementation.callback
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/21_snapshot_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/snapshot.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/snapshot/snapshot_callback_manager.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/snapshot/api_impl_snapshot.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/snapshot/snapshot_socket.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:39:13Z"
platforms:
- '950'
- a3
- a2
---

# aclrtSnapShotCallbackRegister

## 功能说明

为本进程的指定快照阶段注册回调函数，不支持为其他进程注册。其他进程对本进程发起快照操作时，触发本进程预先注册的回调。

## 函数原型

```c
aclError aclrtSnapShotCallbackRegister(aclrtSnapShotStage stage, aclrtSnapShotCallBack callback, void *args)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| stage | 输入 | 触发回调的快照阶段，参见 aclrtSnapShotStage |
| callback | 输入 | 回调函数指针：uint32_t (*)(int32_t deviceId, void* args) |
| args | 输入 | 用户自定义参数，可为 NULL |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 本接口为试验特性，后续版本可能变更，不支持应用于生产环境中。
- Ascend 950 系列中，950PR 支持，950DT 不支持。
- 同一阶段不能重复注册同一回调函数。
- 回调函数仅可用于备份或恢复业务自身状态。禁止在回调中调用任何 Runtime 接口，包括注册或注销回调、锁定或解锁进程、异步拷贝等，否则可能导致进程挂死或出现未定义行为。
