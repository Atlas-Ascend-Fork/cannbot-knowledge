---
type: API
title: aclrtBinaryGetDevAddress
description: 获取算子二进制在 Device 上的地址及大小。
tags:
- task.lookup
- topic.implementation.kernel_launch
- topic.implementation.resource_query
- topic.implementation.api_layer.c_api
status: stable
sources:
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/14_Kernel_loading_and_execution.md
    role: primary
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
    role: header
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/kernel.cpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/runtime.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/program.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/kernel.cc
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

# aclrtBinaryGetDevAddress

## 功能说明

获取算子二进制数据在当前 Device 上的内存地址及大小。

## 函数原型

```c
aclError aclrtBinaryGetDevAddress(const aclrtBinHandle binHandle, void **binAddr, size_t *binSize)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| binHandle | 输入 | 算子二进制句柄，不能为空。 |
| binAddr | 输出 | 用于接收当前 Device 上的内存地址，`binAddr` 不能为空。启用懒加载且二进制尚未装载到当前 Device 时，`*binAddr` 为空指针。 |
| binSize | 输出 | 用于接收二进制数据的大小，单位为 Byte。`binSize` 不能为空。 |

## 返回值说明

返回0表示成功，其他值表示失败。

## 约束说明

- 本接口不会触发懒加载。二进制装载到当前 Device 后，再次查询可获取其实际地址。
