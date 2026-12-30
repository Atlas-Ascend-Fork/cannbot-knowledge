---
type: API
title: ReportInnerErrMsg
description: "上报 CANN 内部错误信息。格式化正文、调用位置后缀及末尾空字符合计不得超过 1024 字节。"
tags:
- task.lookup
- task.debugging
- topic.implementation.error_handling
- topic.implementation.api_layer.cpp_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/22_error_reporting_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/dfx/base/err_msg.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/error_manager/error_manager.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/error_manager/error_manager.h
  role: supporting
source_headers:
- include/dfx/base/err_msg.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T10:29:11Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# ReportInnerErrMsg

## 功能说明

上报 CANN 预定义的内部错误信息。可通过 `REPORT_INNER_ERR_MSG` 宏自动附加调用处的文件名、函数名和行号。该宏会丢弃函数返回值，如需检查结果，请直接调用函数。

## 函数原型

```cpp
int32_t ReportInnerErrMsg(const char *file_name, const char *func, uint32_t line, const char *error_code, const char *format, ...)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| file_name | 输入 | 文件名，使用 `__FILE__`。 |
| func | 输入 | 函数名，使用 `__FUNCTION__`。 |
| line | 输入 | 行号，使用 `__LINE__`。 |
| error_code | 输入 | 预定义的 6 字符内部错误码，如 `E19999`。内部码检查只接受以 `9999` 或 `8888` 结尾的错误码，后者用于参数检查。 |
| format | 输入 | 错误信息 format 字符串 |
| ... | 输入 | 可变参数 |

## 返回值

- `0` 表示成功。
- `-1` 表示失败，包括正文格式化或调用位置后缀追加失败。

## 约束说明

格式化后的正文、`[FUNC:函数名][FILE:文件名][LINE:行号]` 后缀和末尾空字符合计不得超过 1024 字节。
