---
type: API
title: aclrtBinaryLoad
description: 解析加载算子二进制，输出 binHandle 并将二进制数据拷贝至当前Context对应的Device上。
tags:
- task.lookup
- topic.implementation.kernel_launch
- topic.implementation.resource_lifecycle
- topic.implementation.api_layer.c_api
status: stable
sources:
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/14_Kernel_loading_and_execution.md
    role: primary
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
    role: header
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/kernel.cpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_standard_soc.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/runtime.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/program.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/kernel/program.hpp
    role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:04:10Z'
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

# aclrtBinaryLoad

## 功能说明

解析加载算子二进制，输出 binHandle 并将二进制数据拷贝至当前Context对应的Device上。

内部行为（固定 commit 26da5db6598567508909715ff2d07bfc37c27e94 源码结论，不构成跨版本承诺）：

- 从 rtDevBinary_t* 提取 data/length，委托 `rtBinaryLoadWithoutTilingKey(bin->data, bin->length, binHandle)` 到 RTS 层。

## 函数原型

```c
aclError aclrtBinaryLoad(const aclrtBinary binary, aclrtBinHandle *binHandle)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| binary | 输入 | 算子二进制信息，通过 [aclrtCreateBinary](aclrt_create_binary.md) 获取。 |
| binHandle | 输出 | 指向算子二进制的句柄。 |

## 返回值说明

返回0表示成功，其他值表示失败。

## 约束说明
