---
type: API
title: aclrtCacheLastTaskExtendInfo
description: 在捕获或构建模型运行实例时，将自定义扩展信息缓存到当前线程最后下发的任务上。
tags:
- task.lookup
- topic.graph_execution
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/24_other_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/kernel.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
- a3
- a2
- '310p'
---

# aclrtCacheLastTaskExtendInfo

## 功能说明

仅在捕获模型或构建模型运行实例时使用。将自定义扩展信息缓存到当前线程最后下发的任务上。可通过 [aclmdlRIDebugJsonPrint](../model_running_instance_management/aclmdl_ri_debug_json_print.md) 导出 JSON，用 tracing 方式查看。

## 函数原型

```c
aclError aclrtCacheLastTaskExtendInfo(const char* const extendInfoPtr, const size_t infoSize)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| extendInfoPtr | 输入 | Host 内存中 UTF-8 编码的 JSON 字符串地址，不能为空。其他编码可能导致后续调用 `aclmdlRIDebugJsonPrint` 时发生未定义行为。 |
| infoSize | 输入 | 内存大小（字节），范围为 (0, 4096]。超过 4096 字节时仅缓存前 4096 字节。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。