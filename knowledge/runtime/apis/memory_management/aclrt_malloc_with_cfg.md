---
type: API
title: aclrtMallocWithCfg
description: "按 policy 和 cfg 申请 Device 线性内存。可组合基础分配规则与用户态只读选项，带宽选项设置无效。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_memory.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_memory.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_mem.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_base.hpp
  role: supporting
source_headers:
- include/external/acl/acl_rt.h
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
# aclrtMallocWithCfg

## 功能说明

在 Device 上申请线性内存，通过 `policy` 指定分配策略，通过 `cfg` 传入额外的内存配置。

## 函数原型

```c
aclError aclrtMallocWithCfg(void **devPtr, size_t size, aclrtMemMallocPolicy policy, aclrtMallocConfig *cfg)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| devPtr | 输出 | Device 上已分配内存的指针的指针 |
| size | 输入 | 申请内存的大小，单位 Byte，不能为 0 |
| policy | 输入 | 选择当前产品支持的 `aclrtMemMallocPolicy` 分配策略。不要依赖越界值的选页行为。 |
| cfg | 输入 | 内存配置信息，不指定时传 NULL |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- `policy` 可传单个枚举项，也可将基础分配规则、用户态只读选项 `ACL_MEM_ACCESS_USER_SPACE_READONLY` 和带宽选项按位或组合。
- `ACL_MEM_TYPE_HIGH_BAND_WIDTH` 和 `ACL_MEM_TYPE_LOW_BAND_WIDTH` 设置无效，系统按硬件支持情况选择内存类型。
- 310B 不支持 P2P 分配策略。310B、310P 和早期 910 不支持 `ACL_MEM_MALLOC_HUGE1G_ONLY` 和 `ACL_MEM_MALLOC_HUGE1G_ONLY_P2P`。
