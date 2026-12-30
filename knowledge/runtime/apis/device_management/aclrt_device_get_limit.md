---
type: API
title: aclrtDeviceGetLimit
description: 查询 SIMD、SIMT 的进程共享配置，或查询当前 Device 的 L2 Cache 持久化大小。后者仅 Ascend 950 支持。
tags:
- task.lookup
- topic.implementation.resource_query
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/04_device_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-02_Enumerations.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/device.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_device.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_david.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/base_david.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/common/errcode_manage.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-01_aclError.md
  role: supporting
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-28T07:09:42Z'
updated_at: '2026-12-22T08:46:04Z'
platforms:
- '950'
- a3
- a2
---

# aclrtDeviceGetLimit

## 功能说明

获取指定类型的资源限制。SIMD 和 SIMT 选项返回当前进程的配置值，L2 Cache 持久化大小从当前 Device 查询。

## 函数原型

```c
aclError aclrtDeviceGetLimit(aclrtDeviceLimit limit, size_t *value);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| limit | 输入 | `aclrtDeviceLimit` 枚举，取值 0～5。 |
| value | 输出 | 成功时写入资源限制大小，单位 Byte，不能为 `nullptr`。 |

| 值 | `aclrtDeviceLimit` | 查询内容 | 支持的产品 |
| --- | --- | --- | --- |
| 0 | `ACL_RT_DEV_LIMIT_SIMT_STACK_SIZE` | SIMT 栈大小 | Ascend 950 |
| 1 | `ACL_RT_DEV_LIMIT_SIMT_DVG_WARP_STACK_SIZE` | SIMT 分支栈大小 | Ascend 950 |
| 2 | `ACL_RT_DEV_LIMIT_SIMD_STACK_SIZE` | SIMD 栈大小 | Ascend 950、Atlas A3、Atlas A2 |
| 3 | `ACL_RT_DEV_LIMIT_SIMD_PRINTF_FIFO_SIZE_PER_CORE` | SIMD 每核 Printf FIFO 大小 | Ascend 950、Atlas A3、Atlas A2 |
| 4 | `ACL_RT_DEV_LIMIT_SIMT_PRINTF_FIFO_SIZE` | SIMT Printf FIFO 大小 | Ascend 950 |
| 5 | `ACL_RT_DEV_LIMIT_PERSISTING_L2CACHE_SIZE` | 当前 Device 的 L2 Cache 持久化大小 | Ascend 950 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

| 内部错误 / 返回 | 对外 aclError | 触发点 |
| --- | --- | --- |
| —（ACL 层直接返回） | `ACL_ERROR_INVALID_PARAM`（100000） | `value` 为空指针，或 `limit` 不在 `[0, 5]` |
| `RT_ERROR_FEATURE_NOT_SUPPORT` | `ACL_ERROR_RT_FEATURE_NOT_SUPPORT`（207000） | 产品或驱动不支持该资源类型，例如 Atlas A3、Atlas A2 查询 SIMT 或 L2 Cache 持久化大小 |
| 驱动/内部码 | 经 `ErrorcodeManage::GetRtExtErrCode` 映射 | 内部查询失败 |

未登记的内部码（不小于 `RT_ERRORCODE_BASE`）统一落到 `ACL_ERROR_RT_INTERNAL_ERROR`（507000）。

## 约束说明

- SIMD 和 SIMT 配置由当前进程的所有 Device 共享。查询返回瞬时配置值，不保证多线程并发安全。例如，当前 Device 已使用栈大小 A，再用 [aclrtDeviceSetLimit](aclrt_device_set_limit.md) 将配置改为 B。在重新设置 Device 前，查询可得到 B，实际使用的仍为 A。
- Ascend 950 上，`ACL_RT_DEV_LIMIT_SIMT_STACK_SIZE` 返回设置值向上对齐到 128 Byte 后乘以 32 的结果，例如设置 256 返回 8192。`ACL_RT_DEV_LIMIT_SIMT_DVG_WARP_STACK_SIZE` 只做 128 Byte 向上对齐，例如设置 512 返回 512。
- 查询 L2 Cache 持久化大小前，先用 [aclrtSetDevice](aclrt_set_device.md) 等接口指定 Device。不同 Device 的查询结果可以不同。
