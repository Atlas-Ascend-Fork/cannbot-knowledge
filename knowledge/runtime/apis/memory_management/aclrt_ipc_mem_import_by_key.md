---
type: API
title: aclrtIpcMemImportByKey
description: "按 IPC key 导入共享内存，返回当前进程的 Device 地址；可选择开启 P2P，导入前须保证共享内存未释放。"
tags:
- task.lookup
- topic.implementation.cross_process
- topic.implementation.memory_management
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-07_IPC_memory_sharing.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_ipc_memory.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_ipc_memory.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:04:10Z'
platforms:
- '950'
- a3
- a2
- '310p'
- '910'
---
# aclrtIpcMemImportByKey

## 功能说明

导入 IPC 共享内存 key，返回本进程可用的 Device 地址。

## 函数原型

```c
aclError aclrtIpcMemImportByKey(void **devPtr, const char *key, uint64_t flags)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| devPtr | 输出 | Device 内存地址指针 |
| key | 输入 | 共享内存 key |
| flags | 输入 | ACL_RT_IPC_MEM_IMPORT_FLAG_DEFAULT（0）不自动开启 P2P，需另调 aclrtDeviceEnablePeerAccess。ACL_RT_IPC_MEM_IMPORT_FLAG_ENABLE_PEER_ACCESS（1）自动开启 P2P |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 调用前需保证共享内存存在，不能提前释放

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`1_basic_features/memory/10_ipc_memory_withpid/proc_b.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/memory/10_ipc_memory_withpid/proc_b.cpp#L48)
- [`1_basic_features/memory/11_ipc_memory_withoutpid/proc_b.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/memory/11_ipc_memory_withoutpid/proc_b.cpp#L38)
- [`2_advanced_features/notify/0_ipc_notify_withpid/proc_b.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/notify/0_ipc_notify_withpid/proc_b.cpp#L54)
