---
type: API
title: aclmdlRITaskGetParams
description: "读取 RI 任务参数。Runtime 管理的缓存只读，调用方提供的零拷贝 Device 指针仍由调用方管理。同一 RI 不支持并发调用，属于试验特性。"
tags:
- task.lookup
- topic.graph_execution
- topic.implementation.resource_query
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/15_model_running_instance_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/kernel.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-04_Structs.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_standard_soc.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/kernel_utils.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc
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
# aclmdlRITaskGetParams

> **须知：本接口为试验特性，后续版本可能会存在变更，不支持应用于生产环境中。**

## 功能说明

获取任务的参数信息。试验特性。

## 函数原型

```c
aclError aclmdlRITaskGetParams(aclmdlRITask task, aclmdlRITaskParams* params)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| task | 输入 | 从 [aclmdlRIGetTasksByStream](aclmdl_ri_get_tasks_by_stream.md) 获取的 ACL Graph 任务。 |
| params | 输出 | 任务参数。不得修改或释放 Runtime 管理的内存。`ACL_RT_KERNEL_ARGS_DEVICE_BUFFER` 形态的 `deviceBuffer.deviceArgs` 原样返回调用方提供的零拷贝指针，仍由调用方管理。 |

## 返回值说明

返回 0 表示成功，其他值表示失败，请参见 aclError。

## 约束说明

同一 RI 不支持并发调用。

- Runtime 管理的参数缓存会在同一任务下次成功调用 [aclmdlRITaskSetParams](aclmdl_ri_task_set_params.md) 或任务销毁时失效。如需保留，请提前复制。
- 对于 Kernel 任务，[aclmdlRIUpdate](aclmdl_ri_update.md) 应用参数更新或任务禁用时，可能释放 Runtime 分配的原始 Device args。进入更新流程后不得再使用旧地址，即使更新失败也不保证保留旧参数。
- 不得将上述原始 Device args 直接传回 `aclmdlRITaskSetParams`，用于同一任务或其他任务。需要复用其内容时，请在更新前建立独立副本。

## 最小调用示例

- [`6_scenarios/fault_tolerant_exec/0_model_task_fallback/model_task_fallback.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/6_scenarios/fault_tolerant_exec/0_model_task_fallback/model_task_fallback.cpp#L195)
