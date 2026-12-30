---
type: API
title: aclrtGetOpTimeOutInterval
description: 获取硬件支持的算子超时配置的最短时间间隔，单位为微秒。
tags:
- task.lookup
- topic.implementation.resource_query
- topic.implementation.synchronization
- topic.implementation.api_layer.c_api
status: stable
sources:
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/12_execution_control.md
    role: primary
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
    role: header
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/event.cpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_cpu.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_execute_time.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/stars/stars_base.hpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_arch5162.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/arch5162/task_execute_time.cc
    role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T03:37:43Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtGetOpTimeOutInterval

## 功能说明

获取硬件支持的算子超时配置的最短时间间隔，单位为微秒。

## 函数原型

```c
aclError aclrtGetOpTimeOutInterval(uint64_t *interval)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| interval | 输出 | 硬件支持的算子超时配置的最短时间间隔，单位为微秒。 |

## 返回值说明

返回0表示成功，其他值表示失败。

## 约束说明

- 对于 Atlas 200I/500 A2 推理产品（310B）、Atlas 推理系列产品（310P）和 Atlas 训练系列产品（910），本接口只能查询 AI Core 算子的最短时间间隔。
- 调用 [aclrtSetOpExecuteTimeOutV2](aclrt_set_op_execute_time_out_v2.md) 设置大于 0 的超时时间时，按硬件时间间隔向上对齐。通用实现最多按 254 个时间间隔计算，Hisilicon5162A 最多按 256 个时间间隔计算。实际配置值以该接口返回的 `actualTimeout` 为准。
