---
type: API
title: acllogVaList
description: 通过 va_list 记录用户模块产生的日志。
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/log/liblog/slog/dlog_core.c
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

# acllogVaList

## 功能说明

通过 va_list 记录用户模块产生的日志，适用于封装日志函数的场景。参数语义与 [acllogRecord](acllog_record.md) 一致。

## 函数原型

```c
void acllogVaList(int32_t moduleId, int32_t level, const char *fmt, va_list list)
```

## 参数说明

| 参数 | 输入/输出 | 说明 |
| --- | --- | --- |
| moduleId | 输入 | 用户模块 ID 为 `0xff00` 至 `0xffff`，日志中按十进制记录。默认写调测日志，与 `RUN_LOG_MASK` 按位或后写入 run 目录。 |
| level | 输入 | 日志级别。携带 `RUN_LOG_MASK` 时不可使用 `DLOG_DEBUG`，否则该条日志不会落盘。 |
| fmt | 输入 | 待打印的内容。接口不校验内容合法性，单条日志最长 1024 字节，超出截断。 |
| list | 输入 | va_list 可变参数列表 |

## 返回值

无。