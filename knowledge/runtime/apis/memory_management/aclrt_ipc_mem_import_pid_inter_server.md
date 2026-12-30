---
type: API
title: aclrtIpcMemImportPidInterServer
description: 为 Atlas A3 超节点产品批量设置 IPC 共享内存的进程白名单。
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_res.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-04_Structs.md
  role: supporting
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- a3
---
# aclrtIpcMemImportPidInterServer

## 功能说明

批量设置 IPC 共享内存的进程白名单（超节点产品）。

## 函数原型

```c
aclError aclrtIpcMemImportPidInterServer(const char *key, aclrtServerPid *serverPids, size_t num)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| key | 输入 | 先调用 [aclrtIpcMemGetExportKey](aclrt_ipc_mem_get_export_key.md) 获取的非空共享内存 key。 |
| serverPids | 输入 | 非空白名单数组。每项用 `sdid` 标识超节点内的 Device，每项的 `pid` 指针不能为空，指向 Host 侧进程 ID 数组，项内的 `num` 表示该数组长度，不能超过 `INT32_MAX`。 |
| num | 输入 | `serverPids` 数组的元素个数，必须大于 0。 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 仅 A3 超节点产品支持
