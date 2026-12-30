---
type: API
title: aclprofSetConfig
description: "在 Profiling Start 前配置额外采集参数，扩展 CreateConfig 的配置项；支持多次调用，配置字符串最长 256 字节。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-02_Enumerations.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/task_handle/src/prof_params_adapter.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/profimpl/collect/job_wrapper/src/prof_host_ftrace_job.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/common/config/config.h
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/message/prof_params.h
  role: implementation
source_headers:
- include/external/acl/acl_prof.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:39:13Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclprofSetConfig

## 功能说明

[aclprofCreateConfig](../operation_apis/aclprof_create_config.md) 的扩展接口，用于配置额外的性能数据采集参数。支持多次调用。

## 函数原型

```c
aclError aclprofSetConfig(aclprofConfigType configType, const char *config, size_t configLength)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| configType | 输入 | 性能数据采集参数类型，参见 aclprofConfigType |
| config | 输入 | 配置项参数值 |
| configLength | 输入 | config 长度，最大 256 字节 |

### Host 侧 ftrace 配置

每次调用设置一项。

| configType | config 取值 |
| --- | --- |
| `ACL_PROF_FTRACE` | 指定要采集的事件，按 `子系统/事件` 填写，多项用英文逗号分隔，例如 `sched/sched_switch,irq/irq_handler_entry`。 |
| `ACL_PROF_FTRACE_PERIOD` | 采集窗口，范围为 0 至 86400 秒。默认值 0 表示跟随 Profiling 的开始和结束。 |
| `ACL_PROF_FTRACE_BUFSIZE` | 每个 CPU 的环形缓冲区大小，范围为 1024 至 4194304 KB，默认为 4096 KB。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 需在 [aclprofStart](aclprof_start.md) 之前调用。
- 采集 Host 侧 ftrace 需要挂载 tracefs、具备 root 或免密 sudo 权限，且内核支持所选事件。配置成功不保证能采集到数据。

## 最小调用示例

- [`5_performance/profiling/0_create_config/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/5_performance/profiling/0_create_config/main.cpp#L41)
- [`5_performance/profiling/1_msproftx/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/5_performance/profiling/1_msproftx/main.cpp#L152)
