---
type: API
title: aclrtMemMapSetLink
description: "为已导入的物理内存 handle 设置映射访问链路；调用顺序为 ImportFromShareableHandle、SetLink、MapMem。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_vmm.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_vmm.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/inc/runtime/rt_inner_mem.h
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-02_Enumerations.md
  role: supporting
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
- a3
---
# aclrtMemMapSetLink

## 功能说明

设置物理内存 handle 在映射时使用的访问链路类型。

## 函数原型

```c
aclError aclrtMemMapSetLink(aclrtDrvMemHandle handle, aclrtMemLinkType adviceLink)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| handle | 输入 | 物理内存信息 handle（需通过 [aclrtMemImportFromShareableHandle](aclrt_mem_import_from_shareable_handle.md) 获取） |
| adviceLink | 输入 | 内存访问链路类型，须按产品选择下列 `aclrtMemLinkType` 枚举值。 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 先调用 `aclrtMemImportFromShareableHandle` 导入物理内存，再调用本接口设置链路，最后调用 [aclrtMapMem](aclrt_map_mem.md) 建立映射。
- Ascend 950 系列支持 `ACL_RT_MEM_ACCESS_UB_ONE_PORT_PATH`（2，UB 单端口 FM）和 `ACL_RT_MEM_ACCESS_UB_MULTI_PORT_PATH`（3，UB 多端口 CLOS）。
- Atlas A3 系列支持 `ACL_RT_MEM_ACCESS_LINK_SIO`（0）和 `ACL_RT_MEM_ACCESS_LINK_HCCS`（1）。
- 若枚举值合法但产品不支持指定链路，返回 `ACL_ERROR_RT_LINK_TYPE_NOT_SUPPORTED`。
