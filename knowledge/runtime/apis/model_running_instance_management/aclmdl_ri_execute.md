---
type: API
title: aclmdlRIExecute
description: "同步执行由 BuildBegin/BuildEnd 构建的模型运行实例；timeout 为 -1 时永久等待，正值指定毫秒超时。"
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
- '310b'
- '310p'
- '910'
---
# aclmdlRIExecute

## 功能说明

执行模型（同步）。

## 函数原型

```c
aclError aclmdlRIExecute(aclmdlRI modelRI, int32_t timeout)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| modelRI | 输入 | 模型运行实例。通过 BuildBegin/BuildEnd 构建。 |
| timeout | 输入 | -1 永久等待，>0 毫秒超时。 |

## 返回值说明

返回 0 表示成功，其他值表示失败，请参见 aclError。

## 约束说明

本接口仅用于通过 `aclmdlRIBuildBegin` 和 `aclmdlRIBuildEnd` 构建的模型运行实例。模型捕获（ACL Graph）场景请使用 [aclmdlRIExecuteAsync](aclmdl_ri_execute_async.md) 执行根模型。

## 最小调用示例

- [`3_memory_advanced/cache_maintenance/0_prefetch_strategy_comparison/prefetch_strategy_comparison.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/3_memory_advanced/cache_maintenance/0_prefetch_strategy_comparison/prefetch_strategy_comparison.cpp#L120)
