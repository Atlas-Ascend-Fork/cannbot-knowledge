---
type: API
title: acllogCheckDebugLevel
description: 校验用户模块调测日志级别。
tags:
- task.lookup
- task.debugging
- topic.implementation.debugging
- topic.implementation.resource_query
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/23_log_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/dfx/base/acl_log.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/log/liblog/slog/slog_api.cpp
  role: implementation
source_headers:
- include/dfx/base/acl_log.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# acllogCheckDebugLevel

## 功能说明

校验用户模块调测日志级别，用户 moduleId 范围为 0xff00~0xffff。

## 函数原型

```c
int32_t acllogCheckDebugLevel(int32_t moduleId, int32_t logLevel)
```

## 参数说明

| 参数 | 输入/输出 | 说明 |
| --- | --- | --- |
| moduleId | 输入 | 用户模块 ID，不附加 `RUN_LOG_MASK` 等日志类型掩码。带掩码时返回 0。 |
| logLevel | 输入 | 日志级别 |

## 返回值

1：通过；0：不通过。