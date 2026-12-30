---
type: API
title: aclrtSetOpExecuteTimeOut
description: 设置算子执行的超时时间，单位为秒。进程内多次调用以最后一次为准。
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
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_standard_soc.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/runtime.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_execute_time.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/kernel_utils.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/config/mini_v3/dev_info_reg.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/aicpu_timeout/aicpu_timeout_manager.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/aicpu_sched/aicpu_schedule/core/dfx/aicpusd_monitor.cpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/stars/stars_base.hpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/timeout_set/timeout_set_task_v100.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/timeout_set/timeout_set_task_v200_base.cc
    role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T06:48:26Z"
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

# aclrtSetOpExecuteTimeOut

## 功能说明

设置算子执行的超时时间，单位为秒。进程内多次调用以最后一次为准。

## 函数原型

```c
aclError aclrtSetOpExecuteTimeOut(uint32_t timeout)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| timeout | 输入 | 超时时间，单位为秒。传入 `0` 表示请求使用最大超时时间。AI Core 在毫秒级超时模式下的行为见约束说明。 |

## 返回值说明

返回0表示成功，其他值表示失败。

## 约束说明

- 算子下发时指定的超时时间优先于本接口的设置。
- 启用毫秒级超时模式时，若本接口显式传入 `0` 且任务未单独指定超时时间，AI Core 算子将永不超时。此时 [aclrtGetOpExecuteTimeout](aclrt_get_op_execute_timeout.md) 输出 `UINT32_MAX`。
- 当 AI CPU 自监控未关闭且 Runtime 通过 STARS 下发超时配置时，传入 `timeout=0` 会将 AI CPU 自监控的超时阈值设为 28 秒，算子可能在达到最大超时时间前触发自监控超时。310B 的 Ascend EP 形态下，若旧版 AI CPU 软件包不支持关闭自监控，也适用此规则。
- 对于 Ascend 950、Atlas A3 和 Atlas A2 系列产品，建议使用 [aclrtSetOpExecuteTimeOutV2](aclrt_set_op_execute_time_out_v2.md)，该接口以微秒为单位设置并返回实际生效的超时时间。

未设置超时时间时，各产品的默认值如下。

| 产品与运行形态 | AI Core 默认超时时间 | AI CPU 默认超时时间 |
| --- | --- | --- |
| Ascend 950、Atlas A3、Atlas A2 系列产品 | 1091 秒 | 1091 秒 |
| Atlas 200I/500 A2 推理产品（310B），Ascend EP 形态 | 1091 秒 | 1091 秒 |
| Atlas 200I/500 A2 推理产品（310B），Ascend RC 形态 | 1091 秒 | 28 秒 |
| Atlas 推理系列产品（310P） | 547 秒 | 28 秒 |
| Atlas 训练系列产品（910） | 68 秒 | 28 秒 |
