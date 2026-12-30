---
type: API
title: acllogRecord
description: "记录用户模块日志。moduleId 范围为 0xff00 至 0xffff，运行日志不记录 DLOG_DEBUG 级别的消息。"
tags:
- task.lookup
- task.debugging
- topic.implementation.debugging
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/23_log_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/dfx/base/acl_log.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/log/liblog/slog/slog_api.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/log/liblog/slog/dlog_level_mgr.c
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/log/utils/log_level.h
  role: supporting
source_headers:
- include/dfx/base/acl_log.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:39:40Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# acllogRecord

## 功能说明

记录用户模块产生的日志。默认记录调测日志，按位或 `RUN_LOG_MASK` 后记录运行日志。

## 函数原型

```c
void acllogRecord(int32_t moduleId, int32_t level, const char *fmt, ...)
```

## 参数说明

| 参数 | 输入/输出 | 说明 |
| --- | --- | --- |
| moduleId | 输入 | 用户模块 ID，范围为 `0xff00` 至 `0xffff`，可按位或 `RUN_LOG_MASK`。 |
| level | 输入 | 日志级别。`moduleId` 携带 `RUN_LOG_MASK` 时不能传 `DLOG_DEBUG`，否则该条日志不会落盘。 |
| fmt | 输入 | 待打印的内容，单条日志最大长度为 1024 字节，超出时截断。 |

## 返回值

无。
