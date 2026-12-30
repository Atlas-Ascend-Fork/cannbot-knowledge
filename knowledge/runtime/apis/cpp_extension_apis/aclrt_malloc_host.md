---
type: API
title: aclrtMallocHost
description: "C++ 模板调用 aclrtMallocHostWithCfg 申请 Host 内存。310B 的 Ascend RC 形态和 310P 的 Control CPU 开放形态需自行保证 64 字节对齐。"
tags:
- task.lookup
- topic.implementation.memory_management
- topic.implementation.api_layer.cpp_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/26_cpp_extension_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt_api.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-02_host_memory_management.md
  role: supporting
source_headers:
- include/external/acl/acl_rt_api.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T10:29:11Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclrtMallocHost

## 功能说明

申请 Host 内存，通常为首地址 64 字节对齐的锁页内存。使用后调用 `aclrtFreeHost` 或 `aclrtFreeHostWithDevSync` 释放。

本接口仅适用于 C++ 程序，内部调用 [aclrtMallocHostWithCfg](../memory_management/aclrt_malloc_host_with_cfg.md)。

## 函数原型

```cpp
template <typename T>
aclError aclrtMallocHost(T **hostPtr, size_t size, aclrtMallocConfig *cfg = nullptr)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| hostPtr | 输出 | “已分配内存的指针”的指针。 |
| size | 输入 | 申请内存的大小，单位Byte。<br>size不能为0。 |
| cfg | 输入 | 内存配置信息。类型定义请参见aclrtMallocConfig。 |

## 返回值说明

返回0表示成功，返回其他值表示失败，请参见aclError。

## 约束说明

在 310B 的 Ascend RC 形态或 310P 的 Control CPU 开放形态下，Host 与 Device 合一，按普通页分配。如需首地址 64 字节对齐，须由用户自行处理。
