---
type: API
title: aclprofDestroyConfig
description: "销毁通过 aclprofCreateConfig 创建的 Profiling 采集配置。同一个配置对象只能销毁一次。"
tags:
- task.lookup
- topic.performance.analysis
- topic.implementation.resource_lifecycle
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-03_Operation_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_prof.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/msprofiler/prof_acl_api.cpp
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

# aclprofDestroyConfig

## 功能说明

销毁通过 [aclprofCreateConfig](aclprof_create_config.md) 创建的 Profiling 采集配置。

## 函数原型

```c
aclError aclprofDestroyConfig(const aclprofConfig *profilerConfig)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | :---: | --- |
| profilerConfig | 输入 | 待销毁的aclprofConfig类型的指针。类型定义请参见[aclprofConfig](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_prof.h#L104)。 |

## 返回值说明

返回 0 表示成功。传入空指针时返回 `ACL_ERROR_INVALID_PARAM`，其他非 0 值也表示失败。

## 约束说明

- 同一个 `aclprofConfig` 对象只能调用 `aclprofDestroyConfig` 销毁一次，重复销毁可能导致内存错误。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`5_performance/profiling/0_create_config/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/5_performance/profiling/0_create_config/main.cpp#L59)
- [`5_performance/profiling/1_msproftx/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/5_performance/profiling/1_msproftx/main.cpp#L160)
