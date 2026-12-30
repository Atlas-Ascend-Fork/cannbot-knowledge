---
type: API
title: aclrtMemcpyAsync
description: "在指定 Stream 上复制内存。常规 H2D、D2H 复制时，锁页内存可异步复制，识别为非锁页内存时同步复制。EP 形态下不支持异步 H2H 复制。"
tags:
- task.lookup
- topic.data_movement.data_copy
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-03_memory_copy_and_set.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/device/raw_device.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_mem.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/memory/memory_task_v100.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/memory/memory_task_arch5162.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-23T10:24:54Z"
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

实现内存复制。

Ascend EP 形态下，`kind` 为 `ACL_MEMCPY_HOST_TO_DEVICE`（H2D）或 `ACL_MEMCPY_DEVICE_TO_HOST`（D2H）时，Host 侧可使用锁页内存（如通过 `aclrtMallocHost` 申请的内存）或非锁页内存（如通过 `malloc` 申请的内存）。

- 使用锁页内存时，异步执行。调用成功仅表示任务下发成功，需调用 `aclrtSynchronizeStream` 等同步等待接口确认复制完成。
- 驱动支持内存属性查询且 Runtime 识别出非锁页内存时，先同步 Stream，再执行同步复制，复制完成后返回。

## 函数原型

```c
aclError aclrtMemcpyAsync(void *dst, size_t destMax, const void *src, size_t count, aclrtMemcpyKind kind, aclrtStream stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| dst | 输入 | 目的内存地址指针 |
| destMax | 输入 | 目的内存最大长度，单位 Byte |
| src | 输入 | 源内存地址指针 |
| count | 输入 | 内存复制的长度，单位 Byte |
| kind | 输入 | 内存复制类型，见 `aclrtMemcpyKind` |
| stream | 输入 | 指定内存复制使用的 Stream |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- Ascend EP 形态下，Host 到 Host（`ACL_MEMCPY_HOST_TO_HOST`，H2H）复制不支持异步执行，也不支持图捕获。校验通过且需要复制时，先同步 Stream，再执行同步复制。
- Atlas 200I/500 A2 推理产品（310B）在 Ascend RC 形态下运行板端应用时，H2D、D2H、H2H 默认按 Device 内复制处理。
- Atlas 推理系列产品（310P）在 Control CPU 开放形态下运行 Device 侧应用时，H2D、D2H、H2H 默认按 Device 内复制处理。
- 对于 Hisilicon5162A，H2D、D2H、H2H 默认按 Device 内复制处理。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`1_basic_features/memory/2_h2d_async_memory_copy/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/memory/2_h2d_async_memory_copy/main.cpp#L45)
- [`1_basic_features/memory/4_d2h_async_memory_copy/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/memory/4_d2h_async_memory_copy/main.cpp#L45)
- [`1_basic_features/memory/6_d2d_async_memory_copy/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/memory/6_d2d_async_memory_copy/main.cpp#L45)

## 配套 API 与常见组合

- [aclrtCreateStream](../stream_management/aclrt_create_stream.md)——创建用于下发异步复制任务的 Stream。
- [aclrtSynchronizeStream](../stream_management/aclrt_synchronize_stream.md)——异步复制任务下发成功后，等待该 Stream 上的任务执行完成，再使用目标数据。
