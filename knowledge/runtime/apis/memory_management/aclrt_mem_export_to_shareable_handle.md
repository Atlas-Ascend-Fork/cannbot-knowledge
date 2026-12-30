---
type: API
title: aclrtMemExportToShareableHandle
description: "将 Device 物理内存句柄导出为同一 AI Server 内跨进程共享的整数句柄，默认启用进程白名单校验。"
tags:
- task.lookup
- topic.implementation.cross_process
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
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---
# aclrtMemExportToShareableHandle

## 功能说明

导出物理内存 handle 供其他进程共享。

## 函数原型

```c
aclError aclrtMemExportToShareableHandle(aclrtDrvMemHandle handle, aclrtMemHandleType handleType, uint64_t flags, uint64_t *shareableHandle)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| handle | 输入 | 本进程通过 [aclrtMallocPhysical](aclrt_malloc_physical.md) 申请的 Device 物理内存句柄 |
| handleType | 输入 | 预留参数，固定 ACL_MEM_HANDLE_TYPE_NONE |
| flags | 输入 | 是否启用进程白名单校验（DEFAULT / DISABLE_PID_VALIDATION） |
| shareableHandle | 输出 | 标识共享给其他进程的 shareableHandle |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- Atlas 200I/500 A2 推理产品（310B）的 Ascend RC 形态不支持本接口。
- 同一进程中 `handle` 与 `shareableHandle` 一一对应，重复导出同一 `handle` 会报错。
- 在 Ascend 950、Atlas A3、Atlas A2、Atlas 推理和 Atlas 训练系列产品上，同一 AI Server 内跨 Device 共享时还需配合使用 `aclrtDeviceEnablePeerAccess`。
- Atlas A2、Atlas 推理和 Atlas 训练系列产品不支持昇腾虚拟化实例场景。
- 不支持算力分组场景。

## 最小调用示例

- [`1_basic_features/memory/7_physical_memory_sharing_withpid/proc_a.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/memory/7_physical_memory_sharing_withpid/proc_a.cpp#L76)
- [`1_basic_features/memory/8_physical_memory_sharing_withoutpid/proc_a.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/memory/8_physical_memory_sharing_withoutpid/proc_a.cpp#L76)
