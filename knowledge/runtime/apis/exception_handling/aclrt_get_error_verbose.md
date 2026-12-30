---
type: API
title: aclrtGetErrorVerbose
description: 在发生设备故障后获取详细错误信息。必须在获取故障事件之后、提交任务中止之前调用。试验特性。
tags:
- task.lookup
- task.debugging
- topic.implementation.error_handling
- topic.implementation.api_layer.c_api
status: stable
sources:
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/13_exception_handling.md
    role: primary
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
    role: header
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/event.cpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_david.cc
    role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:39:13Z"
platforms:
- '950'
- 'a3'
- 'a2'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtGetErrorVerbose

## 功能说明

在发生设备故障后获取详细错误信息。必须在获取故障事件之后、提交任务中止之前调用。试验特性。

## 函数原型

```c
aclError aclrtGetErrorVerbose(int32_t deviceId, aclrtErrorInfo *errorInfo)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| deviceId | 输入 | Device ID。 |
| errorInfo | 输出 | 错误信息结构体。包含 tryRepair/hasDetail/errorType/detail 等字段。 |

## 返回值说明

返回0表示成功，其他值表示失败。

## 约束说明

- Atlas A3、Atlas A2 系列产品的 `errorInfo->errorType` 仅支持 `ACL_RT_NO_ERROR`、`ACL_RT_ERROR_MEMORY`、`ACL_RT_ERROR_OTHERS`。Ascend 950 还可区分 `ACL_RT_ERROR_L2`、`ACL_RT_ERROR_AICORE`、`ACL_RT_ERROR_LINK` 和 `ACL_RT_ERROR_L3_PORT`。
- 若 `aclrtGetOpTimeOutInterval` 查询到的最短时间间隔小于 100 ms，返回的故障详情可能不准确。
- 本接口为试验特性，后续版本可能变更，不支持应用于生产环境中。

## 最小调用示例

- [`0_quickstart/1_error_handling/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/1_error_handling/main.cpp#L25)
- [`2_advanced_features/callback/2_callback_exception/exception_callback_sample.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/callback/2_callback_exception/exception_callback_sample.cpp#L31)
