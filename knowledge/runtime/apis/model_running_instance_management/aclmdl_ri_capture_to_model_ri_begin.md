---
type: API
title: aclmdlRICaptureToModelRIBegin
description: "将 Stream 任务捕获到条件子图，须在同一 Stream 上调用 aclmdlRICaptureEnd 结束捕获。试验特性，不用于生产环境。"
tags:
- task.lookup
- topic.graph_execution
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/15_model_running_instance_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/model_ri.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/api_error_aclgraph.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_session.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T03:37:43Z"
platforms:
- '950'
- a3
- a2
---
# aclmdlRICaptureToModelRIBegin

> **须知：本接口为试验特性，后续版本可能会存在变更，不支持应用于生产环境中。**

## 功能说明

开始将指定 Stream 上的任务捕获到条件子图中。捕获的任务不会立即执行，由根模型执行时按条件调度。

## 函数原型

```c
aclError aclmdlRICaptureToModelRIBegin(aclrtStream stream, aclmdlRI modelRI, aclmdlRICaptureMode mode)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输入 | 待捕获的 Stream，不能为空。 |
| modelRI | 输入 | 由 [aclmdlRIAddCondTask](aclmdl_ri_add_cond_task.md) 创建的条件子图句柄，不能为空。 |
| mode | 输入 | 捕获模式。 |

## 返回值说明

返回 0 表示成功，其他值表示失败，请参见 aclError。

## 约束说明

- 本接口须与 [aclmdlRICaptureEnd](aclmdl_ri_capture_end.md) 成对使用，且两次调用须指定同一 Stream。
- 不支持单独调用 [aclmdlRIDestroy](aclmdl_ri_destroy.md) 销毁条件子图。

## 最小调用示例

- [`2_advanced_features/model_ri/3_cond_model/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/model_ri/3_cond_model/main.cpp#L87)
