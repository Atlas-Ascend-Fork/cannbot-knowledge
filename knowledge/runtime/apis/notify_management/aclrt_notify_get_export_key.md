---
type: API
title: aclrtNotifyGetExportKey
description: 将本进程中的指定 Notify 设置为 IPC Notify 并返回共享名称 key，用于多 Device 不同进程间任务同步。支持进程白名单校验开关。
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
# aclrtNotifyGetExportKey

## 功能说明

将本进程中的指定 Notify 设置为 IPC Notify，并返回 key（Notify 共享名称），用于多 Device 上不同进程间实现任务同步。

## 函数原型

```c
aclError aclrtNotifyGetExportKey(aclrtNotify notify, char *key, size_t len, uint64_t flags);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| notify | 输入 | 指定 Notify。 |
| key | 输出 | Notify 共享名称。 |
| len | 输入 | 共享名称的缓冲区长度，取值范围为 65 至 `UINT32_MAX`。 |
| flags | 输入 | 是否启用进程白名单校验。ACL_RT_NOTIFY_EXPORT_FLAG_DEFAULT（默认启用校验，需配合 [aclrtNotifySetImportPid](aclrt_notify_set_import_pid.md)）或 ACL_RT_NOTIFY_EXPORT_FLAG_DISABLE_PID_VALIDATION（关闭校验）。宏定义：`ACL_RT_NOTIFY_EXPORT_FLAG_DEFAULT 0x0UL`、`ACL_RT_NOTIFY_EXPORT_FLAG_DISABLE_PID_VALIDATION 0x02UL`。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。`notify` 或 `key` 为空时返回 `ACL_ERROR_INVALID_PARAM`，`len` 超过 `UINT32_MAX` 时返回 `ACL_ERROR_RT_PARAM_INVALID`。

## 约束说明

- Ascend 950 系列中，950PR 支持本接口，950DT 不支持。
- 昇腾虚拟化实例场景不支持该操作。
- 其他进程通过 [aclrtNotifyImportByKey](aclrt_notify_import_by_key.md) 导入共享 Notify。导入前不能提前释放该 Notify，各参与进程用完后都需调用 `aclrtDestroyNotify` 释放。

## 最小调用示例

- [`2_advanced_features/notify/0_ipc_notify_withpid/proc_a.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/notify/0_ipc_notify_withpid/proc_a.cpp#L65)
- [`2_advanced_features/notify/1_ipc_notify_withoutpid/proc_a.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/notify/1_ipc_notify_withoutpid/proc_a.cpp#L66)
