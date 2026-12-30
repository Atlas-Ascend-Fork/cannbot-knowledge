---
type: API
title: aclrtMallocAlign32
description: "在 Device 上分配线性内存，申请大小向上对齐到 32 字节的整数倍，不额外增加 32 字节。"
tags:
- task.lookup
- topic.implementation.memory_management
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-01_device_memory_malloc_and_free.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-02_Enumerations.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/pkg_inc/runtime/rt_external_mem.h
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_memory.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_mem.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_base.hpp
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T07:44:03Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclrtMallocAlign32

## 功能说明

在 Device 上分配线性内存，通过 `*devPtr` 返回首地址。接口将 `size` 向上对齐到 32 字节的整数倍，不额外增加 32 字节。

## 函数原型

```c
aclError aclrtMallocAlign32(void **devPtr, size_t size, aclrtMemMallocPolicy policy)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| devPtr | 输出 | 用于接收 Device 内存首地址的指针，不能为空。 |
| size | 输入 | 申请内存的大小，单位为字节，不能为 0。 |
| policy | 输入 | 传入当前产品支持的 `aclrtMemMallocPolicy` 分配策略。不要依赖越界值的选页行为。 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- Ascend 950PR/950DT 上，本接口的功能等同于 [aclrtMalloc](aclrt_malloc.md)。
- 自行划分大块内存时，每段首地址须按 64 字节对齐。Ascend 950PR/950DT 的每段大小向上对齐到 32 字节的整数倍。Atlas A3、Atlas A2、Atlas 200I/500 A2 推理产品、Atlas 推理系列、Atlas 训练系列和 IPV350 的每段大小向上对齐到 32 字节的整数倍后还须加 32 字节。
- `policy` 通常只允许传入一个枚举项。IPV350 还允许将 `ACL_MEM_MALLOC_HUGE_FIRST`、`ACL_MEM_MALLOC_HUGE_ONLY`、`ACL_MEM_MALLOC_NORMAL_ONLY` 中的一项与 `ACL_MEM_TYPE_LOW_BAND_WIDTH` 或 `ACL_MEM_TYPE_HIGH_BAND_WIDTH` 按位或。
- Atlas 200I/500 A2 推理产品和 IPV350 不支持 P2P 分配策略。这两类产品、Atlas 推理系列和 Atlas 训练系列都不支持 1 GB 大页策略（`ACL_MEM_MALLOC_HUGE1G_ONLY`、`ACL_MEM_MALLOC_HUGE1G_ONLY_P2P`）。
- 分配的内存不会初始化。
