---
type: API
title: aclmdlRIExecuteAsync
description: "在指定 Stream 上异步执行 RI，可运行 CaptureEnd 捕获或 BuildBegin/BuildEnd 显式构建的模型实例。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:39:13Z"
platforms:
- '950'
- a3
- a2
- '310p'
---
# aclmdlRIExecuteAsync

## 功能说明

执行模型（异步）。

## 函数原型

```c
aclError aclmdlRIExecuteAsync(aclmdlRI modelRI, aclrtStream stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| modelRI | 输入 | 模型运行实例。可通过 CaptureEnd 或 BuildBegin/BuildEnd 获取。 |
| stream | 输入 | 指定 Stream 执行推理任务。 |

## 返回值说明

返回 0 表示成功，其他值表示失败，请参见 aclError。

## 约束说明

执行前请确保设备资源充足。模型捕获（ACL Graph）场景下，同一模型运行实例的多次执行会自动串行。如需并行执行，请分别捕获多个模型运行实例。

请执行根模型，不能直接执行 [aclmdlRIAddCondTask](aclmdl_ri_add_cond_task.md) 创建的条件子图。

## 最小调用示例

- [`2_advanced_features/label/0_simple_label/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/label/0_simple_label/main.cpp#L118)
- [`2_advanced_features/model_ri/0_simple_model/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/model_ri/0_simple_model/main.cpp#L104)
- [`2_advanced_features/model_ri/1_model_update/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/model_ri/1_model_update/main.cpp#L107)
