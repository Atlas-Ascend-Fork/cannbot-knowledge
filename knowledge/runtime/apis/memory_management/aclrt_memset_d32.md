---
type: API
title: aclrtMemsetD32
description: "以 uint32_t 为单位同步填充内存，N 表示元素数，容量须至少 N×4 字节；不隐式同步 Device。"
tags:
- task.lookup
- topic.data_movement.memory_access
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-03_memory_copy_and_set.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/common/error_codes_inner.h
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_standard_soc.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:39:13Z"
platforms:
- '950'
- a3
- a2
---
# aclrtMemsetD32

## 功能说明

以 32 位无符号整数为单位同步填充内存。

## 函数原型

```c
aclError aclrtMemsetD32(void *ptr, size_t memSize, uint32_t value, size_t N)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| ptr | 输入 | 内存起始地址指针（仅支持 [aclrtMalloc](aclrt_malloc.md) 或 [aclrtMallocHost](aclrt_malloc_host.md) 申请的内存） |
| memSize | 输入 | 内存最大长度，单位为字节，必须满足 `memSize >= N * 4` |
| value | 输入 | 要填充的 32 位无符号整数值 |
| N | 输入 | 要填充的 32 位无符号整数个数。为 0 时不写内存，直接返回成功 |

## 返回值说明

返回 `ACL_SUCCESS` 表示成功。`N > 0` 时，`ptr` 为空或未按 4 字节对齐、`N * 4` 超出 `size_t` 范围或容量不足，均返回 `ACL_ERROR_INVALID_PARAM`。若 Runtime 返回 `ACL_ERROR_RT_FEATURE_NOT_SUPPORT`，本接口也返回该错误。

## 约束说明

- 立即执行填充，不会隐式同步 Device 或 Stream。
