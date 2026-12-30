---
type: API
title: aclrtMemMapNoAccess
description: "将虚拟地址绑定到物理内存但不建立可访问页表；随后须调用 MemSetAccess 设置访问权限。"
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
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:39:13Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---
# aclrtMemMapNoAccess

## 功能说明

将虚拟内存映射到物理内存，不建立可访问页表。

## 函数原型

```c
aclError aclrtMemMapNoAccess(void *virPtr, size_t size, size_t offset, aclrtDrvMemHandle handle, uint64_t flags)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| virPtr | 输入 | 映射起始虚拟地址，可相对预留的虚拟内存首地址偏移 |
| size | 输入 | 映射大小，单位为字节，须与 [aclrtMallocPhysical](aclrt_malloc_physical.md) 的 `size` 相同，并按 [aclrtMemGetAllocationGranularity](aclrt_mem_get_allocation_granularity.md) 查询的最小粒度对齐 |
| offset | 输入 | 物理内存偏移值，当前只能设置为 0 |
| handle | 输入 | 物理内存信息 handle |
| flags | 输入 | 预留，当前只能设置为 0 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- Atlas 200I/500 A2 推理产品（310B）的 Ascend RC 形态不支持本接口。
- Atlas A2、Atlas A3 和 Ascend 950PR、950DT 系列产品不支持在 PCIe 互连形态的设备上调用本接口。
- 对同一次预留的整段虚拟地址进行划分时，不能同时绑定两个 Device 的物理内存，也不能混用本进程申请和从其他进程导入的物理内存句柄。
- 映射后目标 Device 上尚未建立可访问页表，需先调用 [aclrtMemSetAccess](aclrt_mem_set_access.md)
