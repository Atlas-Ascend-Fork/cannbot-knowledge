---
type: API
title: AlogRecord
description: 记录各模块产生的日志（该接口后续版本将废弃）。
tags:
- task.lookup
- task.debugging
- topic.implementation.debugging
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

# AlogRecord

## 功能说明

记录各模块产生的日志。该接口将在后续版本中废弃，不建议继续使用。

## 函数原型

```c
int32_t AlogRecord(uint32_t moduleId, uint32_t logType, int32_t level, const char *fmt, ...)
```

## 参数说明

| 参数 | 输入/输出 | 说明 |
| --- | --- | --- |
| moduleId | 输入 | 模块 ID |
| logType | 输入 | `DLOG_TYPE_RUN` 表示运行日志，`DLOG_TYPE_DEBUG` 及其他值按调试日志处理。 |
| level | 输入 | 日志级别（DLOG_DEBUG/DLOG_INFO/DLOG_WARN/DLOG_ERROR）。`DLOG_TYPE_RUN` 不能与 `DLOG_DEBUG` 组合使用。 |
| fmt | 输入 | 待打印内容。接口不校验内容合法性，单条最大 1024 字节，超出截断。 |

## 返回值

0 成功，其他值失败。