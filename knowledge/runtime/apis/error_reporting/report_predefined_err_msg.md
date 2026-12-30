---
type: API
title: ReportPredefinedErrMsg
description: "上报 CANN 预定义用户错误。带参数时 key 和 value 须等长，返回 0 不能单独证明错误已记录。"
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

# ReportPredefinedErrMsg

## 功能说明

上报 CANN 预定义的用户错误信息。无参数时只传 `error_code`。带参数时，按 `key` 和 `value` 的对应关系替换错误消息中的占位符。可使用 `REPORT_PREDEFINED_ERR_MSG` 宏。

## 函数原型

```cpp
int32_t ReportPredefinedErrMsg(const char *error_code)
int32_t ReportPredefinedErrMsg(const char *error_code, const std::vector<const char *> &key, const std::vector<const char *> &value)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| error_code | 输入 | 已注册的 6 字符预定义用户错误码，如 `E10001`。 |
| key | 输入 | 预定义参数名称列表，元素个数须与 `value` 相同。 |
| value | 输入 | 与 `key` 逐项对应的参数值列表。 |

## 返回值

- 正常上报成功时返回 `0`。错误管理器初始化失败时也可能返回 `0`，此时未完成记录。
- `key` 和 `value` 长度不同、初始化后找不到错误码或缺少必需参数时，返回 `-1`。
