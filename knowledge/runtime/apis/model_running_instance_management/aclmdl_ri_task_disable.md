---
type: API
title: aclmdlRITaskDisable
description: "将 RI 中指定任务禁用、不再调度，之后须调用 RIUpdate；同一 RI 不支持并发调用，属于试验特性。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v100/api_impl_aclgraph.cc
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
# aclmdlRITaskDisable

> **须知：本接口为试验特性，后续版本可能会存在变更，不支持应用于生产环境中。**

## 功能说明

将指定任务设置为 disable 状态，不再参与调度。试验特性。

## 函数原型

```c
aclError aclmdlRITaskDisable(aclmdlRITask task)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| task | 输入 | 从 [aclmdlRIGetTasksByStream](aclmdl_ri_get_tasks_by_stream.md) 获取的 ACL Graph 任务。 |

## 返回值说明

返回 0 表示成功，其他值表示失败，请参见 aclError。

## 约束说明

- 同一模型运行实例不支持并发调用本接口。禁用任务后需调用 [aclmdlRIUpdate](aclmdl_ri_update.md) 更新模型。
- 不支持禁用通过 `aclrtRecordEventWithFlag` 且 `flag` 为 `ACL_EVENT_RECORD_EXTERNAL` 下发的同步任务。尝试禁用这类任务会导致模型状态异常，无法正常执行。
- 不支持禁用 [条件子图](aclmdl_ri_add_cond_task.md) 中的任务。

## 最小调用示例

- [`6_scenarios/fault_tolerant_exec/0_model_task_fallback/model_task_fallback.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/6_scenarios/fault_tolerant_exec/0_model_task_fallback/model_task_fallback.cpp#L232)
