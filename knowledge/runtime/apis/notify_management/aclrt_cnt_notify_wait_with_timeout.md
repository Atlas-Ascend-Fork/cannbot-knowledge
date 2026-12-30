---
type: API
title: aclrtCntNotifyWaitWithTimeout
description: 阻塞指定 Stream 的运行，直到指定的 CntNotify 完成。异步接口。仅 950 平台支持。
tags:
- task.lookup
- topic.implementation.synchronization
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/09_cntNotify_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/notify.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-04_Structs.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/common/log_inner.h
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:39:13Z"
platforms:
- '950'
---
# aclrtCntNotifyWaitWithTimeout

## 功能说明

阻塞指定 Stream 的运行，直到指定的 CntNotify 完成。异步接口。

## 函数原型

```c
aclError aclrtCntNotifyWaitWithTimeout(aclrtCntNotify cntNotify, aclrtStream stream, aclrtCntNotifyWaitInfo *info);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| cntNotify | 输入 | 需等待的 CntNotify。 |
| stream | 输入 | 指定 Stream。使用默认 Stream 时传入 NULL。多 Stream 同步场景下（如 Stream2 等 Stream1），此处配置为 Stream2。 |
| info | 输入 | 等待配置，不能为空。`aclrtCntNotifyWaitInfo` 的 `isClear` 只能取 0 或 1，分别表示解除等待后保留计数值或自动清零。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。`info` 为空或 `info->isClear` 取值无效时，返回 `ACL_ERROR_INVALID_PARAM`。

## 约束说明

- 仅 Ascend 950PR/Ascend 950DT 支持。