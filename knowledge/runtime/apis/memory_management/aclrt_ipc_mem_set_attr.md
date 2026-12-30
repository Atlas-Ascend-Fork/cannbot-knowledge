---
type: API
title: aclrtIpcMemSetAttr
description: "按 IPC key 设置共享内存的访问链路。Ascend 950PR/950DT 支持 UB 单端口或多端口路径，Atlas A3 支持 SIO 或 HCCS。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/inc/runtime/rt_inner_mem.h
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_david.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_ipc_memory.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T07:44:03Z'
platforms:
- '950'
- a3
---

# aclrtIpcMemSetAttr

## 功能说明

按 IPC 共享内存的 `key` 指定跨片访问时使用的链路。

## 函数原型

```c
aclError aclrtIpcMemSetAttr(const char *key, aclrtIpcMemAttrType type, uint64_t attr)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| key | 输入 | 共享内存的 key，不能为空。 |
| type | 输入 | 当前仅支持 `ACL_RT_IPC_MEM_ATTR_ACCESS_LINK`。 |
| attr | 输入 | 访问链路属性，按产品选择下列取值。 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- Ascend 950PR/950DT 支持 `ACL_RT_IPC_MEM_ATTR_ACCESS_LINK_UB_ONE_PORT_PATH`（2，UB 单端口）和 `ACL_RT_IPC_MEM_ATTR_ACCESS_LINK_UB_MULTI_PORT_PATH`（3，UB 多端口）。如需设置链路，导入进程须在调用 [aclrtIpcMemImportByKey](aclrt_ipc_mem_import_by_key.md) 前设置属性，两次调用使用相同的 `key`。同一 `key` 多次设置时，以最后一次成功设置的值为准。
- Atlas A3 支持 `ACL_RT_IPC_MEM_ATTR_ACCESS_LINK_SIO`（0）和 `ACL_RT_IPC_MEM_ATTR_ACCESS_LINK_HCCS`（1）。在导出进程中设置属性，`key` 须与 [aclrtIpcMemGetExportKey](aclrt_ipc_mem_get_export_key.md) 使用的 `key` 一致。
