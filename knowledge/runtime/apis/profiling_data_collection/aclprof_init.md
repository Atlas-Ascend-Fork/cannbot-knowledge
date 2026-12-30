---
type: API
title: aclprofInit
description: "在 aclInit 后、模型加载前初始化 Profiling。结果路径长度为 1 至 4095 字节，须与 aclprofFinalize 配对使用。"
tags:
- task.lookup
- topic.performance.analysis
- topic.implementation.resource_lifecycle
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/19-01_data_profiling_apis.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_prof.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/msprofiler/prof_acl_api.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/profimpl/adapter/src/msprofiler_acl_api.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/msprof/engine/src/prof_acl_mgr.cpp
  role: implementation
source_headers:
- include/external/acl/acl_prof.h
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

# aclprofInit

## 功能说明

初始化 Profiling 并指定性能数据文件的保存路径。

## 函数原型

```c
aclError aclprofInit(const char *profilerResultPath, size_t length)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| profilerResultPath | 输入 | 性能数据文件保存路径，绝对路径或相对路径 |
| length | 输入 | 传入 `strlen(profilerResultPath)`，取值为 1 至 4095 字节，不含末尾空字符。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 在 [aclInit](../runtime_configuration/acl_init.md) 之后、模型加载之前调用。
- 与 [aclprofFinalize](aclprof_finalize.md) 配对使用，建议整个进程只调用一对。不要与算子订阅流程交叉调用。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`5_performance/profiling/0_create_config/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/5_performance/profiling/0_create_config/main.cpp#L32)
- [`5_performance/profiling/1_msproftx/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/5_performance/profiling/1_msproftx/main.cpp#L142)
