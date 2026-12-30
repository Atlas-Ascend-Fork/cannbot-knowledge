---
type: API
title: aclrtHostRegister
description: "按 type 将 Host 内存注册为 Device 可访问并直接返回映射指针；所得 Device 地址不能用于 Host 内存复制操作。"
tags:
- task.lookup
- topic.implementation.memory_management
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-02_host_memory_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_host_memory.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_host_memory.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:04:10Z'
platforms:
- '950'
- a3
- a2
---
# aclrtHostRegister

## 功能说明

将 Host 内存映射注册为 Device 可访问的内存地址。

内部行为（固定 commit `26da5db6` 源码结论，不构成跨版本承诺）：

- aclrtHostRegisterImpl 校验地址和大小后调用 rtsHostRegister 注册 Host 内存。

## 函数原型

```c
aclError aclrtHostRegister(void *ptr, uint64_t size, aclrtHostRegisterType type, void **devPtr)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| ptr | 输入 | OS 内核版本不高于 5.10 时，须用 aclrtMallocHost 或 aclrtMallocHostWithCfg 申请锁页内存。高于 5.10 时也支持 malloc 申请的非锁页内存。使用前两种接口分配的内存时，偏移后的地址须按 4 KB 对齐 |
| size | 输入 | 内存大小，单位 Byte |
| type | 输入 | 内存注册类型，见 aclrtHostRegisterType |
| devPtr | 输出 | Host 内存映射成的 Device 内存地址 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 该 Device 地址仅支持在 Device 上访问，不能用于内存复制等 Host 操作
