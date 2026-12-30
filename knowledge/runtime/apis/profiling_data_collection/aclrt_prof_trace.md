---
type: API
title: aclrtProfTrace
description: 在网络指定位置下发自定义 Profiling 打点（异步）。
tags:
- task.lookup
- topic.performance.analysis
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/24_other_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/dfx.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/inc/api.hpp
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_david.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/profiler/profiler_task_stars.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/profiler/profiler_c.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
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

# aclrtProfTrace

## 功能说明

支持在网络指定位置下发自定义 Profiling 打点。异步接口，向指定 Stream 下发打点任务。length 建议 18 字节，超出校验报错。

内部行为（固定 commit 源码结论）：实现中调用 `rtsProfTrace(userdata, length, stream)`。

## 函数原型

```c
aclError aclrtProfTrace(void *userdata, int32_t length, aclrtStream stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| userdata | 输入 | 自定义信息 |
| length | 输入 | userdata 长度，建议 18 字节 |
| stream | 输入 | 指定 Stream |

## 返回值说明

返回 0 表示成功，其他值表示失败。
