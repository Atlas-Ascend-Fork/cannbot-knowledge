---
type: API
title: aclrtMalloc
description: "C++ 模板调用 aclrtMallocWithCfg 申请 Device 内存，省略 policy 时使用 ACL_MEM_MALLOC_HUGE_FIRST。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_memory.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_base.hpp
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_mem.cc
  role: implementation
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

# aclrtMalloc

## 功能说明

在 Device 上申请指定大小的线性内存，通过 `*devPtr` 返回 64 字节对齐的首地址。使用后调用 `aclrtFree` 或 `aclrtFreeWithDevSync` 释放。

本接口仅适用于 C++ 程序，内部调用 [aclrtMallocWithCfg](../memory_management/aclrt_malloc_with_cfg.md)。

## 函数原型

```cpp
template <typename T>
aclError aclrtMalloc(T **devPtr, size_t size, aclrtMallocConfig *cfg = nullptr)

template <typename T>
aclError aclrtMalloc(T **devPtr, size_t size, aclrtMemMallocPolicy policy, aclrtMallocConfig *cfg = nullptr)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| devPtr | 输出 | “Device上已分配内存的指针”的指针。 |
| size | 输入 | 申请内存的大小，单位Byte。<br>size不能为0。 |
| policy | 输入 | 选择当前产品支持的 `aclrtMemMallocPolicy` 分配策略。不要依赖越界值的选页行为。 |
| cfg | 输入 | 内存配置信息。类型定义请参见aclrtMallocConfig。 |

## 返回值说明

返回0表示成功，返回其他值表示失败，请参见aclError。

## 约束说明

不带 `policy` 的重载使用 `ACL_MEM_MALLOC_HUGE_FIRST`。显式指定策略时，遵循 `aclrtMallocWithCfg` 的组合规则和产品限制。
