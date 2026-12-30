---
type: API
title: aclGetDeviceCapability
description: 查询对应 Device 的硬件规格大小。
tags:
- task.lookup
- topic.implementation.resource_query
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/24_other_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_base_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/acl.cpp
  role: implementation
source_headers:
- include/external/acl/acl_base_rt.h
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

# aclGetDeviceCapability

## 功能说明

查询指定 Device 的 AI Core 数量、Vector Core 数量或 L2 缓存大小。

## 函数原型

```c
aclError aclGetDeviceCapability(uint32_t deviceId, aclDeviceInfo deviceInfo, int64_t *value)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| deviceId | 输入 | 通过 `aclrtGetDeviceCount` 获取可用设备数 `count`。若 `count ≤ 0` 或 `deviceId ≥ count`，返回 `ACL_ERROR_INVALID_PARAM`。 |
| deviceInfo | 输入 | 取 `ACL_DEVICE_INFO_AI_CORE_NUM`、`ACL_DEVICE_INFO_VECTOR_CORE_NUM` 或 `ACL_DEVICE_INFO_L2_SIZE`。 |
| value | 输出 | 硬件规格值，输出指针不能为空。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。