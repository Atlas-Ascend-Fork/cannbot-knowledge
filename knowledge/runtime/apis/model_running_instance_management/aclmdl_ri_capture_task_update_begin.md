---
type: API
title: aclmdlRICaptureTaskUpdateBegin
description: "对已有任务组开始更新，Stream 此时必须不在捕获状态；更新任务的数量、类型须与原组一致，并与 UpdateEnd 配对。"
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
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
- a3
- a2
- '310p'
---
# aclmdlRICaptureTaskUpdateBegin

## 功能说明

标记待更新任务的开始。

## 函数原型

```c
aclError aclmdlRICaptureTaskUpdateBegin(aclrtStream stream, aclrtTaskGrp handle)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输入 | 指定非空的单算子 Stream，必须不在捕获状态。 |
| handle | 输入 | 先用 `aclmdlRICaptureTaskGrpBegin` 和 `aclmdlRICaptureTaskGrpEnd` 标记任务组，传入后者返回的非空句柄。 |

## 返回值说明

返回 0 表示成功，其他值表示失败，请参见 aclError。

## 约束说明

- 与 `aclmdlRICaptureTaskUpdateEnd` 成对使用，更新的任务数量和类型须与原任务组一致。
- Stream 上不能有尚未结束的任务组标记或更新。同一任务组不能同时更新，组内任务不能已被禁用或回收。
- Atlas A2、A3 系列要求驱动 25.0.RC1 或更高版本，Atlas 推理系列要求驱动 26.0.RC1 或更高版本。
- Atlas A2、A3 系列配套的 Ascend HDK 早于 25.5.X 时，单个 Device 同时更新的任务最多为 1024 × 1024 个，超限将在执行阶段报错。

## 最小调用示例

- [`2_advanced_features/model_ri/1_model_update/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/model_ri/1_model_update/main.cpp#L110)
