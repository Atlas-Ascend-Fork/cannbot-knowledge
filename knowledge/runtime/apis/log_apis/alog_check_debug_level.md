---
type: API
title: AlogCheckDebugLevel
description: 校验调测日志级别（该接口后续版本将废弃）。
tags:
- task.lookup
- task.debugging
- topic.implementation.debugging
- topic.implementation.resource_query
- topic.implementation.api_layer.c_api
- topic.quality.compatibility.deprecation
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/23_log_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/dfx/base/alog_pub.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/log/liblog/slog/slog_api.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/log/liblog/slog/dlog_core.c
  role: implementation
source_headers:
- include/dfx/base/alog_pub.h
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

# AlogCheckDebugLevel

## 功能说明

校验调测日志级别。该接口将在后续版本中废弃，不建议继续使用。

## 函数原型

```c
int32_t AlogCheckDebugLevel(uint32_t moduleId, int32_t level)
```

## 参数说明

| 参数 | 输入/输出 | 说明 |
| --- | --- | --- |
| moduleId | 输入 | 模块 ID |
| level | 输入 | 日志级别，取 `DLOG_DEBUG`、`DLOG_INFO`、`DLOG_WARN` 或 `DLOG_ERROR`。 |

## 返回值

1：级别校验通过；0：不通过。