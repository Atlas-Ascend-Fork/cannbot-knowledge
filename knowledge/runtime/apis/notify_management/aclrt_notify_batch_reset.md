---
type: API
title: aclrtNotifyBatchReset
description: 批量复位 Notify。昇腾虚拟化实例场景不支持该操作。
tags:
- task.lookup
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_event.cc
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
---
# aclrtNotifyBatchReset

## 功能说明

批量复位 Notify。

## 函数原型

```c
aclError aclrtNotifyBatchReset(aclrtNotify *notifies, size_t num);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| notifies | 输入 | 待复位的 Notify 数组，不能为空。 |
| num | 输入 | Notify 数组的长度，取值范围为 1 至 `UINT32_MAX`。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。`notifies` 为空时返回 `ACL_ERROR_INVALID_PARAM`，`num` 超过 `UINT32_MAX` 时返回 `ACL_ERROR_RT_PARAM_INVALID`。遇到第一个复位失败的 Notify 即停止，此前的 Notify 可能已复位。

## 约束说明

- 昇腾虚拟化实例场景不支持该操作。