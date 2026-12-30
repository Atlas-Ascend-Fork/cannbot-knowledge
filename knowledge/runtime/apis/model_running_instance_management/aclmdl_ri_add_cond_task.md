---
type: API
title: aclmdlRIAddCondTask
description: "向处于捕获状态的 Stream 添加条件任务，flags 固定为 0；试验特性，不用于生产环境。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_session.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/api_error_aclgraph.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error_standard_soc.cc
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
# aclmdlRIAddCondTask

> **须知：本接口为试验特性，后续版本可能会存在变更，不支持应用于生产环境中。**

## 功能说明

在 Stream 上添加条件任务。试验特性。

## 函数原型

```c
aclError aclmdlRIAddCondTask(aclmdlRICondTaskParams params, aclrtStream stream, uint32_t flags)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| params | 输入 | 条件任务参数。先调用 [aclmdlRICondHandleCreate](aclmdl_ri_cond_handle_create.md) 创建条件句柄，通过 `params.modelRIArray` 获取本接口创建的条件子图。 |
| stream | 输入 | Stream，须处于捕获状态。 |
| flags | 输入 | 预留参数，当前固定为 0。 |

## 返回值说明

返回 0 表示成功，其他值表示失败，请参见 aclError。

## 约束说明

Stream 必须处于捕获状态。条件子图承载 IF、WHILE 或 SWITCH 的分支或循环体，由父图中的条件任务根据条件值调度。

| 操作对象 | 不支持的接口 |
| --- | --- |
| 条件子图 | `aclmdlRIExecute`、`aclmdlRIExecuteAsync`、`aclmdlRIDestroy`、`aclmdlRIAbort`、`aclmdlRIUpdate`、`aclmdlRIDestroyRegisterCallback`、`aclmdlRIDestroyUnregisterCallback` |
| 条件子图关联的 Stream | `aclrtSetLabel`、`aclrtSwitchLabelByIndex`、`aclrtPersistentTaskClean` |
| 条件子图中的任务 | `aclmdlRITaskSetParams`、`aclmdlRITaskDisable` |

## 最小调用示例

- [`2_advanced_features/model_ri/3_cond_model/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/model_ri/3_cond_model/main.cpp#L85)
