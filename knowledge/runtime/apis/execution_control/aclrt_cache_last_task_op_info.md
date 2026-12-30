---
type: API
title: aclrtCacheLastTaskOpInfo
description: 捕获模式下缓存算子信息到最后下发的任务上。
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

# aclrtCacheLastTaskOpInfo

## 功能说明

基于捕获方式构建模型运行实例场景下，将指定内存中的算子信息缓存到当前线程最后下发的任务上。需配合 [aclmdlRICaptureBegin](../model_running_instance_management/aclmdl_ri_capture_begin.md)/End、[aclrtSetStreamAttribute](../stream_management/aclrt_set_stream_attribute.md) 使用。

捕获开始后，先用 `aclrtSetStreamAttribute` 开启算子信息缓存，再下发算子任务。用 `aclrtGetStreamAttribute` 确认开关已开启后调用本接口，随后关闭开关并结束捕获。销毁模型运行实例时一并释放缓存。

## 函数原型

```c
aclError aclrtCacheLastTaskOpInfo(const void * const infoPtr, const size_t infoSize)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| infoPtr | 输入 | Host 内存中的缓存信息地址，不能为空。 |
| infoSize | 输入 | 内存大小（字节），范围为 (0, 65536]。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。