---
type: API
title: aclsysGetCANNVersion
description: 查询 CANN 软件包版本号（废弃，请使用 aclsysGetVersionNum/Str）。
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/acl.cpp
  role: implementation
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

# aclsysGetCANNVersion

## 功能说明

查询 CANN 软件包版本号。此接口自 CANN 8.5.0 起标记为废弃。请使用 [aclsysGetVersionStr](aclsys_get_version_str.md) 或 [aclsysGetVersionNum](aclsys_get_version_num.md)。

## 函数原型

```c
aclError aclsysGetCANNVersion(aclCANNPackageName name, aclCANNPackageVersion *version)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| name | 输入 | 指定要查询的软件包，参见 `aclCANNPackageName`。未安装该软件包时返回错误 |
| version | 输出 | 用于接收版本号的非空结构体指针 |

## 返回值说明

返回 0 表示成功，其他值表示失败。