---
type: API
title: aclmdlRICaptureGetInfo
description: 获取 Stream 的捕获信息，包括捕获状态和模型运行实例。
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/model_ri.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v100/api_impl_aclgraph.cc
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
# aclmdlRICaptureGetInfo

## 功能说明

获取 Stream 的捕获信息，包括捕获状态和模型运行实例。

## 函数原型

```c
aclError aclmdlRICaptureGetInfo(aclrtStream stream, aclmdlRICaptureStatus *status, aclmdlRI *modelRI)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输入 | 指定 Stream。 |
| status | 输出 | Stream 上任务的捕获状态。 |
| modelRI | 输出 | 暂存捕获任务的模型运行实例。若 Stream 不在捕获状态则无效。 |

## 返回值说明

返回 0 表示成功，其他值表示失败，请参见 aclError。

## 约束说明

`stream` 不能为空，`status` 和 `modelRI` 不能同时为空。Stream 未处于捕获状态时仍可查询 `status`，此时 `modelRI` 无效。

## 最小调用示例

- [`2_advanced_features/model_ri/3_cond_model/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/model_ri/3_cond_model/main.cpp#L72)
