---
type: API
title: aclrtCntNotifyCreate
description: "创建利用计数值实现任务间同步的 CntNotify，计数范围为 1 至 UINT32_MAX；普通 Notify 仅支持计数值 1，仅 Ascend 950PR/950DT 支持 CntNotify。"
tags:
- task.lookup
- topic.implementation.resource_lifecycle
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/09_cntNotify_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/notify.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_david.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error_standard_soc.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
---
# aclrtCntNotifyCreate

## 功能说明

创建 CntNotify，通常用于 Device 间的状态或动作通知。CntNotify 通过计数值实现任务同步，范围为 1 至 UINT32_MAX，普通 Notify 仅支持计数值 1。

- `aclrtCntNotifyCreateImpl` 调用 `rtCntNotifyCreateServer`，后者要求 flag 为 0，后续 `ApiErrorDecorator::CntNotifyCreate` 检查 cntNotify 非空。

## 函数原型

```c
aclError aclrtCntNotifyCreate(aclrtCntNotify *cntNotify, uint64_t flag);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| cntNotify | 输出 | CntNotify 的指针。 |
| flag | 输入 | 预留参数，当前固定配置为 0。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 仅 Ascend 950PR/Ascend 950DT 支持。