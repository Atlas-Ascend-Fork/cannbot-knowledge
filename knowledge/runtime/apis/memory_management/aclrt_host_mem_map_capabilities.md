---
type: API
title: aclrtHostMemMapCapabilities
description: 查询指定硬件加速器是否支持访问通过 aclrtHostRegister 注册的内存。
tags:
- task.lookup
- topic.implementation.resource_query
- topic.data_movement.memory_access
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-02_host_memory_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_host_memory.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_mem.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-02_Enumerations.md
  role: supporting
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---
# aclrtHostMemMapCapabilities

## 功能说明

查询指定硬件加速器是否支持访问通过 [aclrtHostRegister](aclrt_host_register.md) 注册的内存。

## 函数原型

```c
aclError aclrtHostMemMapCapabilities(uint32_t deviceId, aclrtHacType hacType, aclrtHostMemMapCapability *capabilities)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| deviceId | 输入 | Device ID，范围为 `[0, count)`，其中 `count` 由 `aclrtGetDeviceCount` 获取。 |
| hacType | 输入 | HAC 类型，见 aclrtHacType |
| capabilities | 输出 | 非空输出指针。查询成功后，`ACL_RT_HOST_MEM_MAP_SUPPORTED` 表示支持访问，`ACL_RT_HOST_MEM_MAP_NOT_SUPPORTED` 表示不支持。 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。
