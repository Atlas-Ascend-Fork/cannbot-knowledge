---
type: API
title: aclrtIpcMemSetImportPid
description: "为已导出的 IPC 内存 key 设置可导入进程的 PID 数组，配合 IpcMemGetExportKey 的白名单校验使用。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_ipc_memory.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:39:40Z'
platforms:
- '950'
- a3
- a2
- '310p'
- '910'
---
# aclrtIpcMemSetImportPid

## 功能说明

设置 IPC 共享内存的进程白名单。

## 函数原型

```c
aclError aclrtIpcMemSetImportPid(const char *key, int32_t *pid, size_t num)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| key | 输入 | 通过 [aclrtIpcMemGetExportKey](aclrt_ipc_mem_get_export_key.md) 获取的内存 key |
| pid | 输入 | 允许导入内存的进程 ID 数组。容器场景下使用物理机上的进程 ID，可通过 `aclrtDeviceGetBareTgid` 获取。 |
| num | 输入 | `pid` 数组的元素个数，须为可用 `int32_t` 表示的正整数。 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`1_basic_features/memory/10_ipc_memory_withpid/proc_a.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/memory/10_ipc_memory_withpid/proc_a.cpp#L56)
