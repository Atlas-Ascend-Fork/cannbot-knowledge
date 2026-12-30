---
type: API
title: aclrtMemcpy2dAsync
description: "C++ 二维异步复制模板，支持类型化指针，可指定 Stream，内部调用同名 C 接口。"
tags:
- task.lookup
- topic.data_movement.data_copy
- topic.implementation.api_layer.cpp_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/26_cpp_extension_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt_api.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-03_memory_copy_and_set.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/common/internal_error_define.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/device/raw_device.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/cc_manager/cc_manager.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt_api.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-22T13:29:03Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclrtMemcpy2dAsync

## 功能说明

实现二维内存复制，主要用于矩阵数据的复制。

当 Host 内存为锁页内存时，接口调用成功仅表示任务下发成功，需调用 `aclrtSynchronizeStream` 等同步等待接口确认复制完成。

Host 与 Device 互拷时，若驱动支持内存属性查询且 Runtime 识别出非锁页内存，则先同步指定 Stream，再执行同步复制，复制完成后返回。目标 Stream 正在进行图捕获时，不支持此路径。

本模板仅适用于 C++ 程序，内部调用同名 C 接口 `aclrtMemcpy2dAsync`。

## 函数原型

```cpp
template <typename T, typename U>
aclError aclrtMemcpy2dAsync(T *dst, size_t dpitch, const U *src, size_t spitch, size_t width, size_t height, aclrtMemcpyKind kind, aclrtStream stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| dst | 输入 | 目的内存地址。 |
| dpitch | 输入 | 目的内存中相邻两行起始地址的字节间距。 |
| src | 输入 | 源内存地址。 |
| spitch | 输入 | 源内存中相邻两行起始地址的字节间距。 |
| width | 输入 | 每行复制的字节数，最大为 `min(dpitch, spitch, 5000000)`。 |
| height | 输入 | 复制的行数，不能超过 5242880。 |
| kind | 输入 | 内存复制类型，见 `aclrtMemcpyKind`。 |
| stream | 输入 | 指定执行复制任务的 Stream。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。当 `width` 或 `height` 为 0 时，直接返回成功，不执行复制。

## 约束说明

复制方向和产品限制与 [C 接口 aclrtMemcpy2dAsync](../memory_management/aclrt_memcpy2d_async.md) 一致。
