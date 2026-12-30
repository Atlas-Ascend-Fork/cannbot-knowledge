---
type: API
title: aclrtHostRegisterV2
description: "按 flag 注册 Host 内存，可映射或将非锁页内存注册为锁页内存；PINNED 仅适用于非锁页内存，接口不直接返回 Device 指针。"
tags:
- task.lookup
- topic.implementation.memory_management
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-02_host_memory_management.md
  role: primary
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
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-23T09:34:23Z"
platforms:
- '950'
- a3
- a2
---
# aclrtHostRegisterV2

## 功能说明

注册 Host 内存地址。可按 `flag` 将非锁页内存注册为锁页内存，或将 Host 内存映射到 Device。

## 函数原型

```c
aclError aclrtHostRegisterV2(void *ptr, uint64_t size, uint32_t flag)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| ptr | 输入 | 待注册的 Host 内存地址，不能为空。内核版本约束同 [aclrtHostRegister](aclrt_host_register.md)。 |
| size | 输入 | 待注册的内存大小，单位为字节，须大于 0。 |
| flag | 输入 | 注册标志，取值见下表。 |

| 标志 | 值 | 说明 |
| --- | --- | --- |
| `ACL_HOST_REG_MAPPED` | `0x2UL` | 将 Host 内存映射为 Device 可访问的内存，调用 [aclrtHostGetDevicePointer](aclrt_host_get_device_pointer.md) 获取映射后的 Device 地址。 |
| `ACL_HOST_REG_PINNED` | `0x10000000UL` | 将 Host 非锁页内存注册为锁页内存。 |
| `ACL_HOST_REG_READONLY` | `0x8UL` | 将 Host 内存映射为 Device 只读内存。 |
| `ACL_HOST_REG_IOMEMORY` | `0x4UL` | 预留选项，当前不支持。 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- `ACL_HOST_REG_PINNED` 仅适用于 Host 非锁页内存。对于已通过 `aclrtMallocHost` 等接口申请的锁页内存，如需映射到 Device，只需使用 `ACL_HOST_REG_MAPPED`。
- `ACL_HOST_REG_MAPPED`、`ACL_HOST_REG_PINNED` 和 `ACL_HOST_REG_READONLY` 支持按位或组合使用。
- `ACL_HOST_REG_IOMEMORY` 不能与 `ACL_HOST_REG_PINNED` 组合使用。
- 注册与取消注册需成对使用。调用 [aclrtHostUnregister](aclrt_host_unregister.md) 时传入注册时使用的 Host 地址。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`3_memory_advanced/host_register/0_simple_zero_copy/simple_zero_copy.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/3_memory_advanced/host_register/0_simple_zero_copy/simple_zero_copy.cpp#L71)
