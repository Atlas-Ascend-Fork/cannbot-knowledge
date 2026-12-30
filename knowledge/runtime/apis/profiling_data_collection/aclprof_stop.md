---
type: API
title: aclprofStop
description: "按与 Start 一致的配置停止本次 Profiling 采集，与 Start 配对；初始化生命周期结束另用 Finalize。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/msprofiler/prof_acl_api.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/profimpl/adapter/src/msprofiler_adaptor.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/profimpl/adapter/src/msprofiler_acl_api.cpp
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

# aclprofStop

## 功能说明

停止 Profiling 数据采集，与 [aclprofStart](aclprof_start.md) 配对使用。

## 函数原型

```c
aclError aclprofStop(const aclprofConfig *profilerConfig)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| profilerConfig | 输入 | 停止采集的配置，需与 Start 时保持一致 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 与 [aclprofStart](aclprof_start.md) 配对使用。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`5_performance/profiling/0_create_config/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/5_performance/profiling/0_create_config/main.cpp#L58)
- [`5_performance/profiling/1_msproftx/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/5_performance/profiling/1_msproftx/main.cpp#L159)
