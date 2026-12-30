---
type: API
title: RegisterFormatErrorMessage
description: 按 JSON 格式注册预定义错误码信息，供 ReportPredefinedErrMsg 使用。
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
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# RegisterFormatErrorMessage

## 功能说明

按照 JSON 格式注册预定义错误码信息，注册后再调用 [ReportPredefinedErrMsg](report_predefined_err_msg.md) 上报。提供封装宏 REG_FORMAT_ERROR_MSG，定义静态变量在进程加载时完成注册。

## 函数原型

```c
int32_t RegisterFormatErrorMessage(const char *error_msg, size_t error_msg_len)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| error_msg | 输入 | JSON 对象。数组 `error_info_list` 至少包含一条错误信息，可一次注册多条。 |
| error_msg_len | 输入 | `error_msg` 的字节长度，不含结尾的 `\0`。 |

## 返回值

- 0：成功。
- -1：失败。

## 约束说明

- `ErrCode` 应避免与已有错误码重复。
- `Arglist` 用英文逗号分隔参数名，参数个数须与 `ErrMessage` 中的 `%s` 占位符个数一致。