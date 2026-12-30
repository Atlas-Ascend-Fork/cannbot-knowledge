---
type: API
title: aclmdlRIKernelTaskGetAttribute
description: "查询 ACL Graph 中 Cube Core 或 Vector Core 计算任务的属性，包括任务级 Profiling 开关。试验特性。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_task.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/kernel_utils.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-02_Enumerations.md
  role: supporting
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:04:10Z'
platforms:
- '950'
- a3
- a2
---
# aclmdlRIKernelTaskGetAttribute

> **须知：本接口为试验特性，后续版本可能会存在变更，不支持应用于生产环境中。**

## 功能说明

查询 Cube Core 或 Vector Core 上计算任务的属性配置。试验特性。

## 函数原型

```c
aclError aclmdlRIKernelTaskGetAttribute(aclmdlRITask task, aclrtLaunchKernelAttrId attrId, aclrtLaunchKernelAttrValue *attrValue)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| task | 输入 | 先用 `aclmdlRIGetTasksByStream` 获取 ACL Graph 中的任务，再用 `aclmdlRITaskGetType` 确认任务类型为 Cube Core 或 Vector Core 计算任务。 |
| attrId | 输入 | 属性 ID。可用 `ACL_RT_LAUNCH_KERNEL_ATTR_ENABLE_PROFILING` 查询任务级 Profiling 开关。不支持 ENGINE_TYPE、BLOCKDIM_OFFSET、BLOCK_TASK_PREFETCH。 |
| attrValue | 输出 | 属性值。 |

## 返回值说明

返回 0 表示成功，其他值表示失败，请参见 aclError。

## 约束说明

同一 RI 不支持并发调用。
