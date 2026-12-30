---
type: API
title: aclrtGetMemUceInfo
description: 获取发生内存 UCE（不可纠正错误）的虚拟地址和对应的内存长度。本接口为试验特性。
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

# aclrtGetMemUceInfo

## 功能说明

获取发生内存 UCE（不可纠正错误）的虚拟地址和对应的内存长度。

## 函数原型

```c
aclError aclrtGetMemUceInfo(int32_t deviceId, aclrtMemUceInfo *memUceInfoArray, size_t arraySize, size_t *retSize)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| deviceId | 输入 | Device ID，与 [aclrtSetDevice](../device_management/aclrt_set_device.md) 使用的 Device ID 一致。 |
| memUceInfoArray | 输出 | 调用方分配的 `aclrtMemUceInfo` 数组，记录错误虚拟起始地址 `addr` 和内存长度 `len`（Byte）。 |
| arraySize | 输入 | 数组容量，按元素个数计。若小于底层返回的记录数 `count`，接口返回 `ACL_ERROR_INVALID_PARAM`。 |
| retSize | 输出 | 容量检查通过后，实际写入的记录数为 `min(count, 20)`。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 本接口为试验特性，后续版本可能变更，不支持应用于生产环境中。
