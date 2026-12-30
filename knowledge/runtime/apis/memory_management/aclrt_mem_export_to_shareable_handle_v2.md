---
type: API
title: aclrtMemExportToShareableHandleV2
description: "按 shareType 导出物理内存共享句柄，可选择 AI Server 内或跨 Server 共享；跨 Server 仅 A3 支持。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-02_Enumerations.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_vmm.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_mem.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T03:37:43Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---
# aclrtMemExportToShareableHandleV2

## 功能说明

导出物理内存 handle，支持指定共享句柄类型（AI Server 内或跨 Server）。

## 函数原型

```c
aclError aclrtMemExportToShareableHandleV2(aclrtDrvMemHandle handle, uint64_t flags, aclrtMemSharedHandleType shareType, void *shareableHandle)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| handle | 输入 | 本进程通过 [aclrtMallocPhysical](aclrt_malloc_physical.md) 申请的 Device 物理内存句柄。 |
| flags | 输入 | 是否启用进程白名单校验，取值见约束说明。 |
| shareType | 输入 | 共享句柄类型。`ACL_MEM_SHARE_HANDLE_TYPE_DEFAULT` 用于 AI Server 内共享。`ACL_MEM_SHARE_HANDLE_TYPE_FABRIC` 支持 AI Server 内及跨 AI Server 共享，仅 Atlas A3 系列产品支持该选项。 |
| shareableHandle | 输出 | 由调用方提供存储空间。`shareType` 为 `ACL_MEM_SHARE_HANDLE_TYPE_DEFAULT` 时指向 `uint64_t`，为 `ACL_MEM_SHARE_HANDLE_TYPE_FABRIC` 时指向 `aclrtMemFabricHandle`。 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

| `flags` | 进程白名单校验 |
| --- | --- |
| `ACL_RT_VMM_EXPORT_FLAG_DEFAULT`（0） | 启用校验。需调用 [aclrtMemSetPidToShareableHandleV2](aclrt_mem_set_pid_to_shareable_handle_v2.md) 将使用共享句柄的进程 ID 加入白名单。 |
| `ACL_RT_VMM_EXPORT_FLAG_DISABLE_PID_VALIDATION`（1） | 关闭校验，无需设置进程白名单。 |

- 同一进程中 `handle` 与 `shareableHandle` 一一对应，重复导出同一 `handle` 会报错。
- Atlas 200I/500 A2 推理产品（310B）的 Ascend RC 形态不支持本接口。
- 在 Ascend 950、Atlas A3、Atlas A2、Atlas 推理系列产品（310P）和 Atlas 训练系列产品（910）上，同一 AI Server 内跨 Device 共享时还需配合使用 [aclrtDeviceEnablePeerAccess](../device_management/aclrt_device_enable_peer_access.md)。
- 仅 Atlas A3 系列产品支持跨 AI Server 共享。
- Atlas A2、310P 和 910 不支持昇腾虚拟化实例场景。
- 不支持算力分组场景。

## 最小调用示例

- [`1_basic_features/memory/12_cross_server_physical_memory_sharing_withoutpid/server.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/memory/12_cross_server_physical_memory_sharing_withoutpid/server.cpp#L87)
