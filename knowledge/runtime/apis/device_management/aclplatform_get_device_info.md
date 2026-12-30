---
type: API
title: aclplatformGetDeviceInfo
description: 查询 AI 处理器型号的硬件信息。
tags:
- task.lookup
- topic.implementation.resource_query
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/24_other_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_platform.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/platform/acl_platform.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-02_Enumerations.md
  role: supporting
source_headers:
- include/external/acl/acl_platform.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:39:13Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclplatformGetDeviceInfo

## 功能说明

查询对应 AI 处理器型号的硬件信息（如芯片名称、算力等），按 aclplatformDevInfo 类型返回字符串形式的结果。

## 函数原型

```c
aclError aclplatformGetDeviceInfo(aclplatformDevInfo infoType, char *value, uint32_t maxLen)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| infoType | 输入 | 硬件信息类型。`ACL_PLATFORM_MEMORY_BANDWIDTH`（17）查询设备内存带宽，单位为 GB/s。平台信息中的 `SoCInfo.memory_bandwidth` 缺失或为空时，返回 `ACL_ERROR_INVALID_PARAM`。 |
| value | 输出 | 查询结果字符串缓冲区 |
| maxLen | 输入 | `value` 缓冲区大小，单位为字节，需包含字符串结束符。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。