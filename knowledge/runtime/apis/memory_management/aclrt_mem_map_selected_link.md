---
type: API
title: aclrtMemMapSelectedLink
description: 将虚拟地址映射到另一虚拟地址对应的物理地址，可选择 HCCS/SIO 链路。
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_vmm.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:39:13Z"
platforms:
- a3
---
# aclrtMemMapSelectedLink

## 功能说明

将虚拟地址映射到另一虚拟地址对应的物理地址，可选择 HCCS/SIO 链路。

## 函数原型

```c
aclError aclrtMemMapSelectedLink(void *virPtrDst, size_t size, void *virPtrSrc, uint32_t linkIdx)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| virPtrDst | 输入 | 通过 [aclrtReserveMemAddress](aclrt_reserve_mem_address.md) 预留的虚拟内存首地址，不能偏移后传入 |
| size | 输入 | 虚拟内存大小，单位为字节，必须大于 0，且等于源和目标各自的虚拟内存大小 |
| virPtrSrc | 输入 | 已通过 [aclrtMapMem](aclrt_map_mem.md) 映射到物理内存的虚拟内存首地址，不能偏移后传入 |
| linkIdx | 输入 | 链路标识：0=SIO，1=HCCS |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 若源地址范围分段映射到多个物理内存块，目标地址范围会按相同偏移分段映射。解除目标映射时，需对每段分别调用 [aclrtUnmapMem](aclrt_unmap_mem.md)。
