---
type: API
title: aclprofRangeStart
description: "开始 msproftx 计时区间，通过 rangeId 与 aclprofRangeStop 配对，支持在另一线程结束。标识可复用。"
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

# aclprofRangeStart

## 功能说明

记录当前区间的开始时间，通过 `*rangeId` 输出配对标识。可在同一线程或另一线程将该标识传给 [aclprofRangeStop](aclprof_range_stop.md) 结束区间。

## 函数原型

```c
aclError aclprofRangeStart(void *stamp, uint32_t *rangeId)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| stamp | 输入 | [aclprofCreateStamp](aclprof_create_stamp.md) 创建的 Stamp 指针 |
| rangeId | 输出 | 接收当前区间标识的指针，不能为空。标识值可以为 0。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 区间结束前应保持 Stamp 有效，避免用同一个 Stamp 同时开始多个区间。
- 标识与 Stamp 的槽位关联。复用 Stamp 或槽位时，标识可能重复，不能将它作为进程内永久唯一的编号。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`5_performance/profiling/1_msproftx/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/5_performance/profiling/1_msproftx/main.cpp#L107)
