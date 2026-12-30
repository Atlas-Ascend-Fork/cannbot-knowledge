---
type: API
title: aclrtMallocHostWithCfg
description: 申请 Host 锁页内存，支持通过 cfg 指定额外配置信息。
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_mem.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-04_Structs.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-02_Enumerations.md
  role: supporting
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---
# aclrtMallocHostWithCfg

## 功能说明

申请 Host 锁页内存，可通过 `cfg` 指定分配属性。除下述 RC 和 Control CPU 开放形态外，系统保证首地址 64 字节对齐。使用 [aclrtFreeHost](aclrt_free_host.md) 或 [aclrtFreeHostWithDevSync](aclrt_free_host_with_dev_sync.md) 释放。

## 函数原型

```c
aclError aclrtMallocHostWithCfg(void **ptr, uint64_t size, aclrtMallocConfig *cfg)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| ptr | 输出 | 已分配内存的指针的指针 |
| size | 输入 | 申请内存的大小，单位 Byte，不能为 0 |
| cfg | 输入 | 不指定配置时传 NULL。`cfg` 不为 NULL 时，`cfg->attrs` 指针不得为 NULL，`cfg->numAttrs` 指定属性个数。 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 在 310B 的 Ascend RC 形态或 310P 的 Control CPU 开放形态下，Host 与 Device 合一，按普通页分配。若要求首地址 64 字节对齐，须由用户自行处理。
- Ascend 950、Atlas A3 和 Atlas A2 系列支持通过 `ACL_RT_MEM_ATTR_VA_FLAG` 设置 `value.vaFlag`。默认值为 0，设为 1 时启用 VA 一致性。
- 仅 Ascend 950 系列支持指定页大小。将属性的 `attr` 设为 `ACL_RT_MEM_ATTR_HOST_MEM_MALLOC_POLICY`，在 `value.hostMemMallocPolicy` 中选择 `ACL_HOST_MEM_MALLOC_NORMAL`（4 KB）、`ACL_HOST_MEM_MALLOC_HUGE_2M_ONLY`（2 MB）或 `ACL_HOST_MEM_MALLOC_HUGE_1G_ONLY`（1 GB）。实际分配大小按所选页大小向上取整。
- `vaFlag=1` 时，若显式指定页大小，仅支持 2 MB 或 1 GB 大页，指定 4 KB 小页会返回参数错误。
