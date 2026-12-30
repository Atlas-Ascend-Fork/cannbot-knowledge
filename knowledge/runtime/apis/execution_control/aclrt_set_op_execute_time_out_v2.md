---
type: API
title: aclrtSetOpExecuteTimeOutV2
description: 设置算子执行的超时时间，单位为微秒。返回实际生效的超时时间。
tags:
- task.lookup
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
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_cpu.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_arch5162.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/runtime.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/runtime.hpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_execute_time.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/arch5162/task_execute_time.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/stars/stars_base.hpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/timeout_set/timeout_set_task_v100.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/timeout_set/timeout_set_task_v200_base.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/aicpu_sched/aicpu_schedule/core/dfx/aicpusd_monitor.cpp
    role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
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

# aclrtSetOpExecuteTimeOutV2

## 功能说明

设置算子执行的超时时间，单位为微秒。返回实际生效的超时时间。

- 检查 `actualTimeout` 非空后调用 `rtSetOpExecuteTimeOutV2`。对正值按硬件时间间隔向上对齐，通用实现最多按 254 个间隔计算，Hisilicon5162A 最多按 256 个间隔计算。

## 函数原型

```c
aclError aclrtSetOpExecuteTimeOutV2(uint64_t timeout, uint64_t *actualTimeout)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| timeout | 输入 | 超时时间（微秒）。传入 `0` 表示请求最大超时时间，AI Core 的例外见约束说明。 |
| actualTimeout | 输出 | 实际生效的超时时间（微秒）。AI Core 永不超时时输出 `UINT64_MAX`。 |

## 返回值说明

返回0表示成功，其他值表示失败。

## 约束说明

- 算子下发时单独指定的超时时间优先于本接口的设置。
- 对于 Ascend 950、Atlas A3 和 Atlas A2 系列产品，当 [aclrtGetOpTimeOutInterval](aclrt_get_op_time_out_interval.md) 返回的间隔小于 100000 微秒且已启用毫秒级超时模式时，传入 `0` 表示未单独指定超时时间的 AI Core 算子永不超时。
- Atlas 推理系列（310P）和 Atlas 训练系列（910）仅支持设置 AI Core 算子的执行超时。
- 当 AI CPU 自监控未关闭且 Runtime 通过 STARS 下发超时配置时，传入 `0` 会将 AI CPU 自监控阈值设为 28 秒，算子可能在达到最大超时时间前触发自监控超时。
