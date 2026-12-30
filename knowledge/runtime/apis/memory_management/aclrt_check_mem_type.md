---
type: API
title: aclrtCheckMemType
description: "批量检查 Device 内存地址是否匹配 DEV、DVPP 或两者的组合。此版本暂不建议使用 RSVD。"
tags:
- task.lookup
- topic.implementation.resource_query
- topic.memory
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-01_device_memory_malloc_and_free.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/pkg_inc/runtime/rt_external_mem.h
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_memory.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_memory.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_mem.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T07:44:03Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclrtCheckMemType

## 功能说明

批量检查 `addrList` 中的 Device 内存地址是否匹配 `memType` 指定的类型。接口调用成功后，通过 `checkResult` 读取检查结果。

## 函数原型

```c
aclError aclrtCheckMemType(void** addrList, uint32_t size, uint32_t memType, uint32_t *checkResult, uint32_t reserve)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| addrList | 输入 | Device 内存地址数组，不能为空。 |
| size | 输入 | 数组中的地址个数，必须大于 0。 |
| memType | 输入 | 普通 Device 内存用 `ACL_RT_MEM_TYPE_DEV`，DVPP 专用内存用 `ACL_RT_MEM_TYPE_DVPP`。若数组包含这两种类型，将两个宏按位或。 |
| checkResult | 输出 | 非空的结果指针。1 表示匹配，0 表示不匹配。 |
| reserve | 输入 | 预留参数，固定为 0。 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 调用时须有有效的当前 Context。
- Ascend 950PR/950DT 将 DVPP 内存按普通 Device 内存处理，使用 `ACL_RT_MEM_TYPE_DEV`。
- 此版本中，公开宏 `ACL_RT_MEM_TYPE_RSVD` 与 Runtime 预留内存的掩码不一致。启用参数校验时，单独使用该宏或将其与其他类型按位或都会被拒绝，暂不建议使用。
