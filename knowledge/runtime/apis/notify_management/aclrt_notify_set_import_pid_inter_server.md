---
type: API
title: aclrtNotifySetImportPidInterServer
description: 为 Atlas A3 超节点产品设置共享 Notify 的进程白名单。数组每个元素仅支持一个 PID。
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_standard_soc.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- a3
---
# aclrtNotifySetImportPidInterServer

## 功能说明

设置共享 Notify 的进程白名单。该接口仅针对 Atlas A3 超节点产品。

- `aclrtNotifySetImportPidInterServerImpl` 调用 `rtNotifySetImportPidInterServer` 逐项校验并设置白名单。若中途失败，之前处理的条目可能已经生效。

## 函数原型

```c
aclError aclrtNotifySetImportPidInterServer(aclrtNotify notify, aclrtServerPid *serverPids, size_t num);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| notify | 输入 | 指定非空 Notify。必须先调用 [aclrtNotifyGetExportKey](aclrt_notify_get_export_key.md) 获取共享名称。 |
| serverPids | 输入 | 非空的 `aclrtServerPid` 数组。每个元素仅支持一个 PID，`serverPids[i].pid` 不能为空，`serverPids[i].num` 必须为 1。 |
| num | 输入 | serverPids 数组的元素个数，必须大于 0。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 该接口仅针对 Atlas A3 超节点产品。