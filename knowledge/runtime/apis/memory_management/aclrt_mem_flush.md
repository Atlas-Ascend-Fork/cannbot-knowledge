---
type: API
title: aclrtMemFlush
description: "用于将指定范围的 Cache 数据刷新到 DDR 并置为无效。当前版本无需调用本接口维护 CPU 与 NPU 的 Cache 一致性。"
tags:
- task.lookup
- topic.data_movement.memory_access
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-01_device_memory_malloc_and_free.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_memory.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_standard_soc.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_arch5162.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:39:40Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---
# aclrtMemFlush

## 功能说明

用于将指定范围的 Cache 数据刷新到 DDR 并置为无效。当前版本无需调用本接口维护 CPU 与 NPU 的 Cache 一致性。

## 函数原型

```c
aclError aclrtMemFlush(void *devPtr, size_t size)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| devPtr | 输入 | 要 Flush 的 DDR 内存起始地址指针 |
| size | 输入 | 要 Flush 的 DDR 内存大小，单位 Byte，不能为 0 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

标准 SoC 实现通过检查后直接返回，不能仅凭返回成功判断已执行 Cache 操作。
