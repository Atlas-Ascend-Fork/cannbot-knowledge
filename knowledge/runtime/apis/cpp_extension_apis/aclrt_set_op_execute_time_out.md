---
type: API
title: aclrtSetOpExecuteTimeOut
description: "C++ 双参数算子超时封装，以微秒设置并返回实际生效值。任务自身超时优先，传 0 时部分 AI Core 场景永不超时。"
tags:
- task.lookup
- topic.implementation.synchronization
- topic.implementation.api_layer.cpp_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/26_cpp_extension_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt_api.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/event.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/12_execution_control.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_cpu.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt_api.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T10:29:11Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclrtSetOpExecuteTimeOut

## 功能说明

设置算子执行的超时时间。算子下发时单独指定的超时时间优先。本接口仅适用于 C++ 程序，内部调用 [aclrtSetOpExecuteTimeOutV2](../execution_control/aclrt_set_op_execute_time_out_v2.md)。

## 函数原型

```cpp
aclError aclrtSetOpExecuteTimeOut(uint64_t timeout, uint64_t *actualTimeout)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| timeout | 输入 | 超时时间，单位为微秒。传入 `0` 表示请求最大超时时间，AI Core 的例外见约束说明。 |
| actualTimeout | 输出 | 接收实际生效的超时时间，单位为微秒，不能为空。AI Core 永不超时时输出 `UINT64_MAX`。 |

## 返回值说明

返回0表示成功，返回其他值表示失败，请参见aclError。

## 约束说明

- 在 Ascend 950、Atlas A3 和 Atlas A2 系列产品上，当 [aclrtGetOpTimeOutInterval](../execution_control/aclrt_get_op_time_out_interval.md) 返回的间隔小于 100000 微秒且已启用毫秒级超时模式时，传入 `0` 表示未单独指定超时时间的 AI Core 算子永不超时。
- 其他产品限制和 AI CPU 自监控条件见 `aclrtSetOpExecuteTimeOutV2`。
