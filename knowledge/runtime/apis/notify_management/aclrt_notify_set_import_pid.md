---
type: API
title: aclrtNotifySetImportPid
description: 设置共享 Notify 的进程白名单。与 aclrtNotifyGetExportKey 配合，实现多 Device 不同进程间的任务同步。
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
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
# aclrtNotifySetImportPid

## 功能说明

设置共享 Notify 的进程白名单，与 `aclrtNotifyGetExportKey`（启用白名单校验时）配合使用。

## 函数原型

```c
aclError aclrtNotifySetImportPid(aclrtNotify notify, int32_t *pid, size_t num);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| notify | 输入 | 指定 Notify，与 [aclrtNotifyGetExportKey](aclrt_notify_get_export_key.md) 中的 Notify 保持一致。 |
| pid | 输入 | 白名单进程 ID 数组。可通过 aclrtDeviceGetBareTgid 获取（Docker 场景下为物理机进程 ID）。 |
| num | 输入 | 白名单进程数量，须与 pid 数组长度一致，取值范围为 1 至 `INT32_MAX`。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。`notify` 或 `pid` 为空时返回 `ACL_ERROR_INVALID_PARAM`，`num` 超过 `INT32_MAX` 时返回 `ACL_ERROR_RT_PARAM_INVALID`。

## 约束说明

- Ascend 950 系列中，950PR 支持本接口，950DT 不支持。
- 在 Atlas A2 系列产品、Atlas 推理系列产品和 Atlas 训练系列产品上，昇腾虚拟化实例场景不支持该操作。

## 最小调用示例

- [`2_advanced_features/notify/0_ipc_notify_withpid/proc_a.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/notify/0_ipc_notify_withpid/proc_a.cpp#L76)
