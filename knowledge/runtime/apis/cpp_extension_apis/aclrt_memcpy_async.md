---
type: API
title: aclrtMemcpyAsync
description: "C++ 类型化指针的内存复制模板，内部调用同名 C 接口。EP 形态下不支持异步 H2H 复制。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/memory/memory_task_v100.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/memory/memory_task_arch5162.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt_api.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-23T10:30:53Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclrtMemcpyAsync

## 功能说明

本模板仅适用于 C++ 程序，接受类型化指针，内部调用同名 C 接口 `aclrtMemcpyAsync`。

Ascend EP 形态下，`kind` 为 `ACL_MEMCPY_HOST_TO_DEVICE`（H2D）或 `ACL_MEMCPY_DEVICE_TO_HOST`（D2H）时，使用锁页内存可异步复制，调用成功后需通过 `aclrtSynchronizeStream` 等接口等待复制完成。驱动支持内存属性查询且 Runtime 识别出非锁页内存时，先同步 Stream，再执行同步复制。

## 函数原型

```cpp
template <typename T, typename U>
aclError aclrtMemcpyAsync(T *dst, size_t destMax, const U *src, size_t count, aclrtMemcpyKind kind, aclrtStream stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| dst | 输入 | 目的内存地址指针。 |
| destMax | 输入 | 目的内存地址的最大内存长度，单位Byte。 |
| src | 输入 | 源内存地址指针。 |
| count | 输入 | 内存复制的长度，单位Byte。 |
| kind | 输入 | 内存复制的类型。类型定义请参见aclrtMemcpyKind。 |
| stream | 输入 | 指定内存复制使用的 Stream，类型见 `aclrtStream`。 |

## 返回值说明

返回0表示成功，返回其他值表示失败，请参见aclError。


## 约束说明

- Ascend EP 形态下，Host 到 Host（`ACL_MEMCPY_HOST_TO_HOST`，H2H）复制不支持异步执行，也不支持图捕获。校验通过且需要复制时，先同步 Stream，再执行同步复制。
- Atlas 200I/500 A2 推理产品（310B）在 Ascend RC 形态下运行板端应用时，H2D、D2H、H2H 默认按 Device 内复制处理。
- Atlas 推理系列产品（310P）在 Control CPU 开放形态下运行 Device 侧应用时，H2D、D2H、H2H 默认按 Device 内复制处理。
- 对于 Hisilicon5162A，H2D、D2H、H2H 默认按 Device 内复制处理。

其他约束与 [C 接口 aclrtMemcpyAsync](../memory_management/aclrt_memcpy_async.md) 一致。
