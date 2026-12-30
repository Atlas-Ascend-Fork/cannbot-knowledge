---
type: API
title: aclprofRangePushEx
description: "在 aclrt 和 <<<>>> 场景下，于算子加载前缓存 Tensor 信息，配合 aclprofRangePop 上报。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/profapi/src/prof_inner_api.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/profapi/src/prof_tx_plugin.cpp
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

# aclprofRangePushEx

## 功能说明

在 `aclrt` 和 `<<<>>>` 场景下，于算子加载前调用本接口。当 `messageType` 为 `MESSAGE_TYPE_TENSOR_INFO` 时，缓存 Tensor 信息供 [aclprofRangePop](aclprof_range_pop.md) 上报。

## 函数原型

```c
aclError aclprofRangePushEx(aclprofEventAttributes *attr)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| attr | 输入 | 待上报的 Tensor 信息，参见 aclprofEventAttributes |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

本接口保存 `attr` 指针。应在同一线程中配对调用 `aclprofRangePop`，并保持 `attr` 及其关联数据有效，直至该调用完成。
