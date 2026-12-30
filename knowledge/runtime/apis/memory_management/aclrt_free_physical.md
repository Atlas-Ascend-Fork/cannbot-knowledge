---
type: API
title: aclrtFreePhysical
description: "释放物理内存句柄。若仍有虚拟地址映射，解除映射后物理内存才能真正释放。"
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
# aclrtFreePhysical

## 功能说明

释放通过 [aclrtMallocPhysical](aclrt_malloc_physical.md) 申请的物理内存。

## 函数原型

```c
aclError aclrtFreePhysical(aclrtDrvMemHandle handle)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| handle | 输入 | 待释放的物理内存信息 handle |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- Atlas 200I/500 A2 推理产品（310B）的 Ascend RC 形态不支持本接口。
- 若物理内存仍与虚拟地址映射，调用本接口不会立即释放物理内存。还需调用 [aclrtUnmapMem](aclrt_unmap_mem.md) 解除映射。

## 最小调用示例

- [`1_basic_features/memory/12_cross_server_physical_memory_sharing_withoutpid/client.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/memory/12_cross_server_physical_memory_sharing_withoutpid/client.cpp#L126)
- [`1_basic_features/memory/12_cross_server_physical_memory_sharing_withoutpid/server.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/memory/12_cross_server_physical_memory_sharing_withoutpid/server.cpp#L148)
- [`1_basic_features/memory/7_physical_memory_sharing_withpid/proc_a.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/memory/7_physical_memory_sharing_withpid/proc_a.cpp#L104)
