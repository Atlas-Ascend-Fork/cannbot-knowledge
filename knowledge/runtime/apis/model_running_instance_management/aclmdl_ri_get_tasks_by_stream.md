---
type: API
title: aclmdlRIGetTasksByStream
description: "枚举指定 Stream 中的 RI 任务；先传 NULL 查询数量，再提供任务数组读取列表，属于试验特性。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/stream.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/common/errcode_manage.cc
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
---
# aclmdlRIGetTasksByStream

> **须知：本接口为试验特性，后续版本可能会存在变更，不支持应用于生产环境中。**

## 功能说明

获取指定模型 Stream 中的任务，不含 Runtime 内部任务。试验特性。

## 函数原型

```c
aclError aclmdlRIGetTasksByStream(aclrtStream stream, aclmdlRITask *tasks, uint32_t *numTasks)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输入 | 通过 [aclmdlRIGetStreams](aclmdl_ri_get_streams.md) 获取的、与模型运行实例关联的 Stream。 |
| tasks | 输入&输出 | 传入 NULL 获取数量；传入数组获取列表。 |
| numTasks | 输入&输出 | 非空指针。`tasks` 为 `NULL` 时输出任务总数，传入数组时输入数组容量，输出实际写入的任务数。 |

## 返回值说明

返回 0 表示成功，其他值表示失败，请参见 aclError。

`tasks` 数组容量不足时，接口仍会写入可容纳的任务，并返回 `ACL_ERROR_RT_INSUFFICIENT_INPUT_ARRAY`。此时 `*numTasks` 是实际写入的任务数。如需重新查询总数，请将 `tasks` 置为 `NULL` 后再次调用。

## 约束说明

试验特性，不支持应用于生产环境。

## 最小调用示例

- [`2_advanced_features/model_ri/5_reusable_buffer_reset/reusable_buffer_reset.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/model_ri/5_reusable_buffer_reset/reusable_buffer_reset.cpp#L116)
- [`6_scenarios/fault_tolerant_exec/0_model_task_fallback/model_task_fallback.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/6_scenarios/fault_tolerant_exec/0_model_task_fallback/model_task_fallback.cpp#L167)
