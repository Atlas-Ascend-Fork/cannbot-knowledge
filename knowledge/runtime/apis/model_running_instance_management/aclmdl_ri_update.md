---
type: API
title: aclmdlRIUpdate
description: "更新模型运行实例，应用支持的任务参数修改和任务禁用操作。仅更新外部 Event Record 且仍为外部 Record 时，跳过本接口。试验特性。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-04_Structs.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/memory/memory_task.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v100/api_impl_aclgraph.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T03:38:32Z"
platforms:
- '950'
- a3
- a2
---
# aclmdlRIUpdate

> **须知：本接口为试验特性，后续版本可能会存在变更，不支持应用于生产环境中。**

## 功能说明

更新指定的模型运行实例，应用支持的任务参数修改和任务禁用操作。

## 函数原型

```c
aclError aclmdlRIUpdate(aclmdlRI modelRI)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| modelRI | 输入 | 指定模型运行实例。 |

## 返回值说明

返回 0 表示成功，其他值表示失败，请参见 aclError。

## 约束说明

- 如需分析 Profiling 数据，须在模型首次执行前完成所有参数更新。Profiling 不支持在模型执行过程中动态更新上报的算子参数。
- 仅当本次待更新的任务全部为外部 Event Record，且更新后仍为外部 Event Record（`recordFlag` 为 `ACL_EVENT_RECORD_EXTERNAL`）时，[aclmdlRITaskSetParams](aclmdl_ri_task_set_params.md) 成功后应直接调用 [aclmdlRIExecuteAsync](aclmdl_ri_execute_async.md)。两者之间调用 `aclmdlRIUpdate` 会导致模型状态异常，无法正常执行。
- 外部 Event Record 更新须与其他参数更新、任务禁用分开处理。先调用本接口完成其他更新，再设置外部 Event Record 的参数。
- 更新后，同一模型运行实例中的每个外部 Record 或 Wait 任务须分别绑定不同的 Event。

## 最小调用示例

- [`6_scenarios/fault_tolerant_exec/0_model_task_fallback/model_task_fallback.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/6_scenarios/fault_tolerant_exec/0_model_task_fallback/model_task_fallback.cpp#L233)
