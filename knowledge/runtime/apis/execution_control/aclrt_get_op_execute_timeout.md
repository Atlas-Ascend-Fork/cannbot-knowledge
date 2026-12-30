---
type: API
title: aclrtGetOpExecuteTimeout
description: "查询算子实际执行超时，返回毫秒值；已设置时返回实际值，未设置时返回默认超时。"
tags:
- task.lookup
- topic.implementation.resource_query
- topic.implementation.synchronization
- topic.implementation.api_layer.c_api
status: stable
sources:
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/12_execution_control.md
    role: primary
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
    role: header
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/device.cpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/kernel_utils.cc
    role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:39:13Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtGetOpExecuteTimeout

## 功能说明

获取算子执行的超时时间。

## 函数原型

```c
aclError aclrtGetOpExecuteTimeout(uint32_t *const timeoutMs)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| timeoutMs | 输出 | 超时时间，单位为毫秒。已设置时返回实际生效值，未设置时返回默认值。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 在 Ascend 950、Atlas A3 和 Atlas A2 系列产品上，若算子永不超时，则 `*timeoutMs` 为 `UINT32_MAX`。
