---
type: API
title: aclmdlRITaskSetParams
description: "设置 RI 任务参数，未使用字节须清零，并确保修改后依赖正确；同一 RI 不支持并发调用，属于试验特性。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/kernel.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_standard_soc.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/kernel_utils.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model_utils.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:39:13Z"
platforms:
- '950'
- a3
- a2
---
# aclmdlRITaskSetParams

> **须知：本接口为试验特性，后续版本可能会存在变更，不支持应用于生产环境中。**

## 功能说明

设置任务的参数信息。试验特性。

## 函数原型

```c
aclError aclmdlRITaskSetParams(aclmdlRITask task, aclmdlRITaskParams* params)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| task | 输入 | 从 [aclmdlRIGetTasksByStream](aclmdl_ri_get_tasks_by_stream.md) 获取的 ACL Graph 任务。设置前先调用 [aclmdlRITaskGetParams](aclmdl_ri_task_get_params.md) 查询参数。 |
| params | 输入 | 参数信息。未使用字节必须清零。 |

## 返回值说明

返回 0 表示成功，其他值表示失败，请参见 aclError。

## 约束说明

- 同一 RI 不支持并发调用。修改后需确保各任务的依赖关系正确。不支持修改 [条件子图](aclmdl_ri_add_cond_task.md) 中的任务参数。
- 为 Kernel 任务传入 Device args 时，调用方须保证这块内存在使用期间有效。
- 不得将 [aclmdlRITaskGetParams](aclmdl_ri_task_get_params.md) 返回的由 Runtime 分配的原始 Device args 直接传给本接口，即使目标是其他任务。如需复用其内容，请先建立独立副本，原始内存可能在模型更新时释放。

## 最小调用示例

- [`6_scenarios/fault_tolerant_exec/0_model_task_fallback/model_task_fallback.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/6_scenarios/fault_tolerant_exec/0_model_task_fallback/model_task_fallback.cpp#L231)
