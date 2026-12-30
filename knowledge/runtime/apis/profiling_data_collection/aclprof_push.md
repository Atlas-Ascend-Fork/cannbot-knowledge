---
type: API
title: aclprofPush
description: "以 Stamp 开始 msproftx 计时，在同一线程调用 aclprofPop 记录结束时间并上报。"
tags:
- task.lookup
- topic.performance.analysis
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/19-02_msproftx_extension_apis.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_prof.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/msprofiler/prof_acl_core.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/profimpl/adapter/src/msproftx_adaptor.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/msprof/msproftx/src/msprof_tx_manager.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/msprof/msproftx/src/prof_stamp_pool.cpp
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

# aclprofPush

## 功能说明

记录开始时间戳并将 Stamp 压栈。配对的 [aclprofPop](aclprof_pop.md) 记录结束时间、写入 Push/Pop 事件类型并上报。

## 函数原型

```c
aclError aclprofPush(void *stamp)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| stamp | 输入 | [aclprofCreateStamp](aclprof_create_stamp.md) 创建的 Stamp 指针 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

`aclprofPush` 和 `aclprofPop` 须在同一线程中配对调用。如需跨线程计时，请使用 [aclprofRangeStart](aclprof_range_start.md) 和 [aclprofRangeStop](aclprof_range_stop.md)。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`5_performance/profiling/1_msproftx/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/5_performance/profiling/1_msproftx/main.cpp#L104)
