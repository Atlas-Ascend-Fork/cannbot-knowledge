---
type: API
title: aclrtMemUceRepair
description: 修复发生内存 UCE（不可纠正错误）的虚拟地址。本接口为试验特性。
tags:
- task.lookup
- task.debugging
- topic.implementation.error_handling
- topic.memory
- topic.implementation.api_layer.c_api
status: stable
sources:
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/13_exception_handling.md
    role: primary
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
    role: header
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/event.cpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/pkg_inc/runtime/runtime/event.h
    role: header
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-22T08:45:04Z'
platforms:
- '950'
- 'a3'
- 'a2'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtMemUceRepair

## 功能说明

修复发生内存 UCE（不可纠正错误）的虚拟地址。

## 函数原型

```c
aclError aclrtMemUceRepair(int32_t deviceId, aclrtMemUceInfo *memUceInfoArray, size_t arraySize)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| deviceId | 输入 | Device ID，与 [aclrtSetDevice](../device_management/aclrt_set_device.md) 使用的 Device ID 一致。 |
| memUceInfoArray | 输入 | 待修复的 `aclrtMemUceInfo` 数组，可通过 [aclrtGetMemUceInfo](aclrt_get_mem_uce_info.md) 获取。每个元素的 `reserved` 字段须置零。 |
| arraySize | 输入 | 待修复的记录数，最多 20 条。使用查询结果时传入实际返回的 `retSize`。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 本接口为试验特性，后续版本可能变更，不支持应用于生产环境中。
