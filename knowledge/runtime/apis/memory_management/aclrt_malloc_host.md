---
type: API
title: aclrtMallocHost
description: 申请 Host 锁页内存。310B 的 Ascend RC 形态或 310P 的 Control CPU 开放形态下，需自行保证首地址对齐。
tags:
- task.lookup
- topic.implementation.memory_management
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-02_host_memory_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_host_memory.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_host_memory.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_mem.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---
# aclrtMallocHost

## 功能说明

申请 Host 锁页内存。除下述 RC 和 Control CPU 开放形态外，系统保证首地址 64 字节对齐。使用 [aclrtFreeHost](aclrt_free_host.md) 或 [aclrtFreeHostWithDevSync](aclrt_free_host_with_dev_sync.md) 释放。

- aclrtMallocHostImpl 调用 rtMallocHost 分配锁页内存。

## 函数原型

```c
aclError aclrtMallocHost(void **hostPtr, size_t size)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| hostPtr | 输出 | 已分配内存的指针的指针 |
| size | 输入 | 申请内存的大小，单位 Byte，不能为 0 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 分配的内存不会初始化，建议使用前先调用 `aclrtMemset`。
- 内部不会隐式 Device 同步或流同步
- 过多锁页内存会降低系统性能。建议预先分配并复用，避免频繁申请和释放。
- 在 310B 的 Ascend RC 形态或 310P 的 Control CPU 开放形态下，Host 与 Device 合一，按普通页分配。若要求首地址 64 字节对齐，须由用户自行处理。在这些形态下自行划分大块内存时，每段大小应为 `ALIGN_UP(len, 32) + 32` 字节，每段首地址需按 64 字节对齐。

## 最小调用示例

- [`1_basic_features/device/1_device_multi_thread/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/device/1_device_multi_thread/main.cpp#L93)
- [`1_basic_features/device/2_device_P2P/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/device/2_device_P2P/main.cpp#L62)
- [`1_basic_features/memory/0_h2h_memory_copy/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/memory/0_h2h_memory_copy/main.cpp#L31)
