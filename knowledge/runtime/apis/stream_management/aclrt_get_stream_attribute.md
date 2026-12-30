---
type: API
title: aclrtGetStreamAttribute
description: "查询 Stream 属性。查询优先级须显式传入非空 Stream，查询失败模式时能否传入 NULL 取决于产品。"
tags:
- task.lookup
- topic.implementation.resource_query
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/06_stream_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/stream.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/runtime.cc
  role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T07:44:03Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtGetStreamAttribute

## 功能说明

获取指定 Stream 的属性值。

## 函数原型

```c
aclError aclrtGetStreamAttribute(aclrtStream stream, aclrtStreamAttr stmAttrType, aclrtStreamAttrValue *value)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输入 | 指定 Stream。 |
| stmAttrType | 输入 | 属性类型（aclrtStreamAttr）。 |
| value | 输出 | 接收属性值的指针，查询任何属性时均不能为空。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 查询优先级（`ACL_STREAM_ATTR_PRIORITY`）时，必须显式传入非空 Stream。
- 查询失败模式（`ACL_STREAM_ATTR_FAILURE_MODE`）时，950、A3、A2 支持传入 `stream = NULL` 查询默认 Stream。910、310P、310B 不支持传入 `NULL`。
- IPV350、Hisilicon5162A 不支持本接口。

## 最小调用示例

- [`2_advanced_features/kernel/4_launch_blocking/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/kernel/4_launch_blocking/main.cpp#L280)
