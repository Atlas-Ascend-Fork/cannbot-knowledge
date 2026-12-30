---
type: API
title: aclrtSetStreamAttribute
description: "设置已创建 Stream 的溢出检测、Launch Blocking 等属性；不同于创建前设置 StreamConfigHandle 配置。"
tags:
- task.lookup
- topic.implementation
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-02_Enumerations.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/runtime.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc
  role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T03:37:43Z"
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

# aclrtSetStreamAttribute

## 功能说明

设置 Stream 属性值，包括溢出检测属性、Launch Blocking Mode 等。

## 函数原型

```c
aclError aclrtSetStreamAttribute(aclrtStream stream, aclrtStreamAttr stmAttrType, aclrtStreamAttrValue *value)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输入 | 指定 Stream。 |
| stmAttrType | 输入 | 属性类型（aclrtStreamAttr）。 |
| value | 输入 | 属性值（aclrtStreamAttrValue）。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 仅 Ascend 950、Atlas A3、Atlas A2 系列产品支持 `ACL_STREAM_LAUNCH_BLOCKING_MODE` 属性。
- Ascend 950、Atlas A3、Atlas A2 系列产品支持通过 `stream=NULL` 指定默认 Stream，但不支持对默认 Stream 设置 `ACL_STREAM_ATTR_FAILURE_MODE`（Failure Mode）。
- Atlas 200I/500 A2 推理产品（310B）、Atlas 推理系列产品（310P）和 Atlas 训练系列产品（910）不支持指定默认 Stream。
- IPV350 不支持本接口。

## 最小调用示例

- [`2_advanced_features/kernel/4_launch_blocking/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/kernel/4_launch_blocking/main.cpp#L273)
