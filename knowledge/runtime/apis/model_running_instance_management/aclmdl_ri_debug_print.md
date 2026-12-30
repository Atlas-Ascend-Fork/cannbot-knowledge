---
type: API
title: aclmdlRIDebugPrint
description: 在 aclmdlRICaptureEnd 后打印模型运行实例的内部信息。CANN 8.5.0 起已废弃，请使用 aclmdlRIDebugJsonPrint。
tags:
- task.lookup
- task.debugging
- topic.graph_execution
- topic.implementation.debugging
- topic.implementation.api_layer.c_api
- topic.quality.compatibility.deprecation
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/15_model_running_instance_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/model_ri.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/model_aclgraph.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-22T08:45:48Z"
platforms:
- '950'
- a3
- a2
- '310p'
---
# aclmdlRIDebugPrint

## 功能说明

在维测场景下打印模型运行实例的内部信息，包括 Device ID、Stream ID、Task ID 等。

本接口自 CANN 8.5.0 起已废弃，请使用 [aclmdlRIDebugJsonPrint](aclmdl_ri_debug_json_print.md)。

## 函数原型

```c
aclError aclmdlRIDebugPrint(aclmdlRI modelRI)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| modelRI | 输入 | [aclmdlRICaptureEnd](aclmdl_ri_capture_end.md) 输出的有效模型运行实例。 |

## 返回值说明

返回 0 表示成功，其他值表示失败，请参见 aclError。

## 约束说明

仅支持在 `aclmdlRICaptureEnd` 之后打印模型信息。
