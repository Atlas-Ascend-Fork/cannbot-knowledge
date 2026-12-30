---
type: API
title: aclrtGetStreamAvailableNum
description: "查询当前 Device 剩余可用的 Stream 数量。调用前应初始化输出变量，成功返回后检查其值是否已更新。"
tags:
- task.lookup
- topic.implementation.resource_query
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/06_stream_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/stream.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_res.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_base.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_win.cc
  role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:23:35Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtGetStreamAvailableNum

## 功能说明

查询当前 Device 上剩余可用的 Stream 数量，正常查询结果为 Stream 资源总量减去已用量。

## 函数原型

```c
aclError aclrtGetStreamAvailableNum(uint32_t *streamCount)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| streamCount | 输出 | 剩余可用的 Stream 数量，调用前应初始化输出变量。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 部分驱动兼容路径可能返回成功但未写入 `streamCount`。如需识别这种情况，可在调用前将 `*streamCount` 初始化为 `UINT32_MAX`，成功返回后检查其值是否已更新。
- IPV350 不支持本接口。
