---
type: API
title: aclprofStart
description: "在模型执行前启动 Profiling，采集调用之后的数据。重复 Start 不用于扩展采集设备或更新配置，需 Stop 后按目标配置重新 Start。"
tags:
- task.lookup
- topic.performance.analysis
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/19-01_data_profiling_apis.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_prof.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/profimpl/adapter/src/msprofiler_acl_api.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/msprof/engine/src/prof_acl_mgr.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/msprofiler/prof_acl_api.cpp
  role: implementation
source_headers:
- include/external/acl/acl_prof.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:39:40Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclprofStart

## 功能说明

下发 Profiling 请求，使能数据采集。在模型执行前调用，采集到的数据为该接口之后的数据。

## 函数原型

```c
aclError aclprofStart(const aclprofConfig *profilerConfig)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| profilerConfig | 输入 | Profiling 配置数据，通过 [aclprofCreateConfig](../operation_apis/aclprof_create_config.md) 创建 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- `aclprofStart` 与 [aclprofStop](aclprof_stop.md) 配对使用。需要变更采集设备或配置时，先调用 `aclprofStop`，再按目标配置调用 `aclprofStart`。
- 在版本 `26da5db6` 中，重复 Start 通过前置检查后，只比较本次指定且有采集记录的 Device 的采集开关（`profSwitch`）。没有记录的 Device 会被跳过。任一开关不一致时返回 `ACL_ERROR_INVALID_PROFILING_CONFIG`。
- 如果没有发现不一致，接口返回 `ACL_SUCCESS`，即使本次指定的 Device 全都被跳过。此时不会启动新的 Device 采集，也不会应用本次配置。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`5_performance/profiling/0_create_config/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/5_performance/profiling/0_create_config/main.cpp#L48)
- [`5_performance/profiling/1_msproftx/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/5_performance/profiling/1_msproftx/main.cpp#L153)
