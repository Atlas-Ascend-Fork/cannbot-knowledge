---
type: API
title: aclrtReserveMemAddress
description: 预留虚拟内存，用于后续映射物理内存。
tags:
- task.lookup
- topic.implementation.memory_management
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-04_virtual_memory_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/pkg_inc/driver/ascend_hal_base.h
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_mem.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:41:16Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---
# aclrtReserveMemAddress

## 功能说明

预留虚拟内存，用于后续映射物理内存。

## 函数原型

```c
aclError aclrtReserveMemAddress(void **virPtr, size_t size, size_t alignment, void *expectPtr, uint64_t flags)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| virPtr | 输出 | 已分配的虚拟内存地址的指针的指针 |
| size | 输入 | 虚拟内存大小，单位 Byte，不能为 0 |
| alignment | 输入 | 虚拟地址对齐值，当前只能设置为 0 |
| expectPtr | 输入 | 传 nullptr 时由系统自动分配；传非 nullptr 时指定期望的起始地址（试验特性） |
| flags | 输入 | 预留参数，建议固定配置为 0 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- Atlas 200I/500 A2 推理产品（310B）的 Ascend RC 形态不支持本接口。
- 仅当 `expectPtr` 非 `nullptr`、由用户指定起始地址时，该功能为试验特性，后续版本可能变更，不支持应用于生产环境中。
- Ascend 950PR 和 950DT 系列产品仅支持将 `expectPtr` 设为 `nullptr`。
- `expectPtr` 非空时，指定的起始地址须未被占用且位于 16T 至 24T 范围内。地址须按 2 MB 对齐。`size` 不超过 512 MB 时，还须按不小于 `size` 的最小 2 的幂对齐。超过 512 MB 时，地址须按 1 GB 对齐。
- 预留的虚拟内存单进程仅支持 [aclrtMemcpyAsync](aclrt_memcpy_async.md) 跨 Device 复制

## 最小调用示例

- [`1_basic_features/memory/12_cross_server_physical_memory_sharing_withoutpid/client.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/memory/12_cross_server_physical_memory_sharing_withoutpid/client.cpp#L98)
- [`1_basic_features/memory/12_cross_server_physical_memory_sharing_withoutpid/server.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/memory/12_cross_server_physical_memory_sharing_withoutpid/server.cpp#L65)
- [`1_basic_features/memory/7_physical_memory_sharing_withpid/proc_a.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/memory/7_physical_memory_sharing_withpid/proc_a.cpp#L53)
