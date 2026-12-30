---
type: API
title: aclrtNotifyImportByKey
description: 在本进程中获取 key 的信息，返回本进程可使用的 Notify 指针。可请求开启对端 Device 的 Notify 访问。
tags:
- task.lookup
- topic.implementation.cross_process
- topic.implementation.synchronization
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/08_notify_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/notify.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/common/log_inner.h
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:39:13Z"
platforms:
- '950'
- a3
- a2
- '310p'
- '910'
---
# aclrtNotifyImportByKey

## 功能说明

在本进程中获取 key 的信息，并返回本进程可以使用的 Notify 指针。与 `aclrtNotifyGetExportKey` 等接口配合实现多 Device 不同进程间的任务同步。

## 函数原型

```c
aclError aclrtNotifyImportByKey(aclrtNotify *notify, const char *key, uint64_t flags);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| notify | 输出 | Notify 指针。 |
| key | 输入 | Notify 共享名称。必须先调用 [aclrtNotifyGetExportKey](aclrt_notify_get_export_key.md) 获取后再作为入参传入。 |
| flags | 输入 | 指定跨 Device 的 Notify 访问方式。`ACL_RT_NOTIFY_IMPORT_FLAG_DEFAULT`（`0x0UL`）需配合 `aclrtDeviceEnablePeerAccess` 使用。`ACL_RT_NOTIFY_IMPORT_FLAG_ENABLE_PEER_ACCESS`（`0x02UL`）在导入时请求开启对端 Notify 访问。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。`notify` 或 `key` 为空时返回 `ACL_ERROR_INVALID_PARAM`。

## 约束说明

- Ascend 950 系列中，950PR 支持本接口，950DT 不支持。
- 在 Atlas A2 系列产品、Atlas 推理系列产品和 Atlas 训练系列产品上，昇腾虚拟化实例场景不支持该操作。
- 调用前需确保 IPC Notify 未提前释放。

## 最小调用示例

- [`2_advanced_features/notify/0_ipc_notify_withpid/proc_b.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/notify/0_ipc_notify_withpid/proc_b.cpp#L73)
- [`2_advanced_features/notify/1_ipc_notify_withoutpid/proc_b.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/notify/1_ipc_notify_withoutpid/proc_b.cpp#L82)
