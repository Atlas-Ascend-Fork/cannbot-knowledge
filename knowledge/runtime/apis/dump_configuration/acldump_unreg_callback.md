---
type: API
title: acldumpUnregCallback
description: 取消注册 Dump 数据回调函数，与 acldumpRegCallback 配对使用。
tags:
- task.lookup
- task.debugging
- topic.implementation.debugging
- topic.implementation.callback
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/18_dump_configuration.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_dump.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/adump/adump/host/adx_datadump_callback.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/adump/adump/adx_dump_process.cpp
  role: implementation
source_headers:
- include/external/acl/acl_dump.h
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

# acldumpUnregCallback

## 功能说明

取消 Dump 数据回调函数注册。若多个模型共用同一回调，可在所有模型执行结束后统一取消注册。

## 函数原型

```c
void acldumpUnregCallback()
```

## 参数说明

无

## 返回值说明

无

## 约束说明

- 必须在 [acldumpRegCallback](acldump_reg_callback.md) 之后调用才有效。若流程中使用了 `aclmdlInitDump`，应先调用 `aclmdlFinalizeDump`，再取消注册。

## 最小调用示例

- [`5_performance/adump/1_adump_callback/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/5_performance/adump/1_adump_callback/main.cpp#L178)
