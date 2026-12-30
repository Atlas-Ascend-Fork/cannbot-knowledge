---
type: API
title: aclrtPointerGetAttributes
description: "查询指针所在位置、页表大小等内存属性；禁止传入通过 aclrtHostRegister 或 aclrtHostGetDevicePointer 获得的 Device 地址。"
tags:
- task.lookup
- topic.implementation.resource_query
- topic.data_movement.memory_access
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-05_unified_addressing.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_memory.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_mem.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:04:10Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---
# aclrtPointerGetAttributes

## 功能说明

获取内存属性信息，包括位置、页表大小等。

内部行为（固定 commit `26da5db6` 源码结论，不构成跨版本承诺）：

- aclrtPointerGetAttributesImpl 调用 rtsPointerGetAttributes 获取底层信息。

## 函数原型

```c
aclError aclrtPointerGetAttributes(const void *ptr, aclrtPtrAttributes *attributes)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| ptr | 输入 | 内存地址，不允许传入通过 [aclrtHostRegister](aclrt_host_register.md) 或 [aclrtHostGetDevicePointer](aclrt_host_get_device_pointer.md) 获得的 Device 地址，否则行为未定义 |
| attributes | 输出 | 内存属性信息 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。
