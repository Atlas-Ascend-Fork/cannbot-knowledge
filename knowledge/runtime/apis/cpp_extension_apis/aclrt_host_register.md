---
type: API
title: aclrtHostRegister
description: "C++ Host 内存注册模板：type 重载直接返回 Device 指针，flag 重载支持映射或将非锁页内存注册为锁页内存。"
tags:
- task.lookup
- topic.implementation.memory_management
- topic.implementation.api_layer.cpp_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/26_cpp_extension_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt_api.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-02_host_memory_management.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/dev_guide/12_recommended_apis_and_typical_scenarios.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_host_memory.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_host_memory.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/device/raw_device.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/common/register_memory.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_mem.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt_api.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-23T09:34:23Z"
platforms:
- '950'
- a3
- a2
---

# aclrtHostRegister

## 功能说明

注册 Host 内存地址。C++ 提供两个重载。

- 四参数重载按 `type` 调用 C 接口 [aclrtHostRegister](../memory_management/aclrt_host_register.md)，通过 `devPtr` 返回映射后的 Device 地址。
- 三参数重载按 `flag` 调用 C 接口 [aclrtHostRegisterV2](../memory_management/aclrt_host_register_v2.md)，不直接返回 Device 地址。

## 函数原型

```cpp
template <typename T>
aclError aclrtHostRegister(T *ptr, uint64_t size, aclrtHostRegisterType type, T **devPtr)

template <typename T>
aclError aclrtHostRegister(T *ptr, uint64_t size, uint32_t flag)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| ptr | 输入 | Host内存地址。<br>支持直接传入通过aclrtMallocHost或aclrtMallocHostWithCfg接口申请的Host内存地址，也支持对该Host内存地址进行地址偏移后传入，但偏移后的内存地址需要满足4KB页对齐要求。<br>当os内核版本为5.10或更低时，使用非锁页内存会导致异常，因此必须调用aclrtMallocHost或aclrtMallocHostWithCfg接口来申请Host锁页内存。<br>当os内核版本为5.10以上时，支持使用非锁页的Host内存，因此既支持调用aclrtMallocHost或aclrtMallocHostWithCfg接口申请Host锁页内存，也支持使用malloc接口申请Host非锁页内存。使用malloc接口申请的Host内存无需4KB页对齐。 |
| size | 输入 | 内存大小，单位Byte。 |
| type | 输入 | 内存注册类型。类型定义请参见aclrtHostRegisterType。 |
| devPtr | 输出 | Host内存映射成的Device可访问的内存地址。<br>该地址仅支持在Device上访问，例如作为核函数的参数，供Device的AI Core访问。若涉及Host侧的内存处理，需使用原始Host内存地址。 |
| flag | 输入 | 三参数重载的注册标志，取值见下表。 |

| 标志 | 值 | 说明 |
| --- | --- | --- |
| `ACL_HOST_REG_MAPPED` | `0x2UL` | 将 Host 内存映射为 Device 可访问的内存，调用 [aclrtHostGetDevicePointer](aclrt_host_get_device_pointer.md) 获取映射后的 Device 地址。 |
| `ACL_HOST_REG_PINNED` | `0x10000000UL` | 将 Host 非锁页内存注册为锁页内存。 |
| `ACL_HOST_REG_READONLY` | `0x8UL` | 将 Host 内存映射为 Device 只读内存。 |
| `ACL_HOST_REG_IOMEMORY` | `0x4UL` | 预留选项，当前不支持。 |

## 返回值说明

返回 0 表示成功，其他值表示失败，参见 `aclError`。

## 约束说明

- `ACL_HOST_REG_PINNED` 仅适用于 Host 非锁页内存。对于已通过 `aclrtMallocHost` 等接口申请的锁页内存，如需映射到 Device，只需使用 `ACL_HOST_REG_MAPPED`。
- `ACL_HOST_REG_MAPPED`、`ACL_HOST_REG_PINNED` 和 `ACL_HOST_REG_READONLY` 支持按位或组合使用。
- `ACL_HOST_REG_IOMEMORY` 不能与 `ACL_HOST_REG_PINNED` 组合使用。
- 注册与取消注册需成对使用。调用 [aclrtHostUnregister](aclrt_host_unregister.md) 时传入注册时使用的 Host 地址。
