---
type: API
title: aclrtMemcpyAsyncWithCondition
description: "实现内存复制，支持锁页和非锁页 Host 内存。CANN 9.2.0 起已废弃，建议使用 aclrtMemcpyAsync。"
tags:
- task.lookup
- topic.data_movement.data_copy
- topic.implementation.api_layer.c_api
- topic.quality.compatibility.deprecation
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
# aclrtMemcpyAsyncWithCondition

## 功能说明

实现内存复制。

Ascend EP 形态下，`kind` 为 `ACL_MEMCPY_HOST_TO_DEVICE`（H2D）或 `ACL_MEMCPY_DEVICE_TO_HOST`（D2H）时，Host 侧可使用锁页内存（如通过 `aclrtMallocHost` 申请的内存）或非锁页内存（如通过 `malloc` 申请的内存）。

- 使用锁页内存时，异步执行。调用成功仅表示任务下发成功，需调用 `aclrtSynchronizeStream` 等同步等待接口确认复制完成。
- 使用非锁页内存时，复制完成后才返回。

## 函数原型

```c
aclError aclrtMemcpyAsyncWithCondition(void *dst, size_t destMax, const void *src, size_t count, aclrtMemcpyKind kind, aclrtStream stream)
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

- 本接口在 CANN 9.2.0 版本标记为废弃，建议使用 [aclrtMemcpyAsync](aclrt_memcpy_async.md)。
- 执行锁页检查时，若驱动不支持查询 Host 内存的锁页状态，则返回 `ACL_ERROR_RT_FEATURE_NOT_SUPPORT`。
- Ascend EP 形态下，Host 到 Host（`ACL_MEMCPY_HOST_TO_HOST`，H2H）复制不支持异步执行，也不支持图捕获。校验通过且需要复制时，先同步 Stream，再执行同步复制。
- Atlas 200I/500 A2 推理产品（310B）在 Ascend RC 形态下运行板端应用时，H2D、D2H、H2H 默认按 Device 内复制处理。
- Atlas 推理系列产品（310P）在 Control CPU 开放形态下运行 Device 侧应用时，H2D、D2H、H2H 默认按 Device 内复制处理。
