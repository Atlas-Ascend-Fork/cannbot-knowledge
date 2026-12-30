---
type: API
title: aclprofRangePop
description: "与 aclprofRangePushEx 配对，在算子加载后上报缓存的 Tensor 信息。"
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

# aclprofRangePop

## 功能说明

在 `aclrt` 和 `<<<>>>` 场景下，先在算子加载前调用 [aclprofRangePushEx](aclprof_range_push_ex.md)，再在加载后调用本接口上报缓存的 Tensor 信息。

## 函数原型

```c
aclError aclprofRangePop()
```

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

与 `aclprofRangePushEx` 在同一线程中配对调用。
