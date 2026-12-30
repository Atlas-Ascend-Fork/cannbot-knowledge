---
type: API
title: aclrtGetVersion
description: 查询 ACL 接口版本号。CANN 9.2.0 起已废弃，请使用 aclsysGetVersionNum 或 aclsysGetVersionStr。
tags:
- task.lookup
- topic.implementation.resource_query
- topic.implementation.api_layer.c_api
- topic.quality.compatibility.deprecation
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/24_other_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/acl_rt_impl_base.cpp
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-22T08:45:48Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclrtGetVersion

## 功能说明

查询 ACL 接口版本号，格式为 A.B.C，分别表示主版本号、次版本号和补丁版本号。

本接口自 CANN 9.2.0 起已废弃，请使用 [aclsysGetVersionNum](aclsys_get_version_num.md) 或 [aclsysGetVersionStr](aclsys_get_version_str.md)。

## 函数原型

```c
aclError aclrtGetVersion(int32_t *majorVersion, int32_t *minorVersion, int32_t *patchVersion)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| majorVersion | 输出 | 主版本号 |
| minorVersion | 输出 | 次版本号 |
| patchVersion | 输出 | 补丁版本号 |

## 返回值说明

返回 0 表示成功，其他值表示失败。
