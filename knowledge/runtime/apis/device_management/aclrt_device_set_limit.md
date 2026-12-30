---
type: API
title: aclrtDeviceSetLimit
description: 设置 SIMD、SIMT 的进程共享配置，或设置当前 Device 的 L2 Cache 持久化大小。后者仅 Ascend 950 支持。
tags:
- task.lookup
- topic.implementation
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/acl.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_device.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_david.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/runtime.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/runtime_v200/runtime_adapt.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/common/errcode_manage.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/env_vars/ASCEND_RT_VISIBLE_DEVICES.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-01_aclError.md
  role: supporting
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-28T07:09:42Z'
updated_at: '2026-12-23T03:34:13Z'
platforms:
- '950'
- a3
- a2
---

# aclrtDeviceSetLimit

## 功能说明

设置指定类型的资源限制。SIMD 和 SIMT 配置由当前进程的所有 Device 共享，L2 Cache 持久化大小按 Device 单独设置。

## 函数原型

```c
aclError aclrtDeviceSetLimit(aclrtDeviceLimit limit, size_t value);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| limit | 输入 | `aclrtDeviceLimit` 枚举，取值 0～5。 |
| value | 输入 | 资源限制的大小，单位 Byte。取值范围由 `limit` 决定，不能超过 `UINT32_MAX`。 |

| 值 | `aclrtDeviceLimit` | 设置内容 |
| --- | --- | --- |
| 0 | `ACL_RT_DEV_LIMIT_SIMT_STACK_SIZE` | SIMT 栈大小 |
| 1 | `ACL_RT_DEV_LIMIT_SIMT_DVG_WARP_STACK_SIZE` | SIMT 分支栈大小 |
| 2 | `ACL_RT_DEV_LIMIT_SIMD_STACK_SIZE` | SIMD 栈大小 |
| 3 | `ACL_RT_DEV_LIMIT_SIMD_PRINTF_FIFO_SIZE_PER_CORE` | SIMD 每核 Printf FIFO 大小 |
| 4 | `ACL_RT_DEV_LIMIT_SIMT_PRINTF_FIFO_SIZE` | SIMT Printf FIFO 大小 |
| 5 | `ACL_RT_DEV_LIMIT_PERSISTING_L2CACHE_SIZE` | 当前 Device 的 L2 Cache 持久化大小 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

| 内部错误 / 返回 | 对外 aclError | 触发点 |
| --- | --- | --- |
| —（ACL 层直接返回） | `ACL_ERROR_INVALID_PARAM`（100000） | `limit` 不在 `[0, 5]`，或 `value` 超过 `UINT32_MAX` |
| `RT_ERROR_INVALID_VALUE` | `ACL_ERROR_RT_PARAM_INVALID`（107000） | 例如 SIMT 栈和分支栈同时为 0，或 L2 Cache 持久化大小超过当前 Device 的 L2 Cache 总容量 |
| `RT_ERROR_DEVICE_ID` | `ACL_ERROR_RT_INVALID_DEVICEID`（107001） | 用户设备编号 0 无法映射到有效的可见 Device |
| `RT_ERROR_FEATURE_NOT_SUPPORT` | `ACL_ERROR_RT_FEATURE_NOT_SUPPORT`（207000） | 产品或驱动不支持该资源类型 |
| 驱动/内部码 | 经 `ErrorcodeManage::GetRtExtErrCode` 映射 | Context 无效或驱动设置失败 |

未登记的内部码（不小于 `RT_ERRORCODE_BASE`）统一落到 `ACL_ERROR_RT_INTERNAL_ERROR`（507000）。

## 约束说明

- Ascend 950 支持 `limit` 的全部取值（0～5）。Atlas A3、Atlas A2 仅支持 SIMD 栈大小（2）和 SIMD 每核 Printf FIFO 大小（3），不支持 SIMT 相关选项和 L2 Cache 持久化大小。
- 设置了 `ASCEND_RT_VISIBLE_DEVICES` 时，需确保当前进程至少有一个有效的可见 Device。
- SIMD 和 SIMT 资源限制可通过 [aclInit](../runtime_configuration/acl_init.md) 的配置文件设置。使用本接口时，建议在 `aclInit` 之后、[aclrtSetDevice](aclrt_set_device.md) 之前设置。若已多次调用 `aclrtSetDevice`，需配对调用 [aclrtResetDevice](aclrt_reset_device.md) 使引用计数归零，再调用本接口并重新指定 Device，使新配置生效。
- 设置 L2 Cache 持久化大小前，需先用 `aclrtSetDevice` 等接口指定 Device。`value` 的范围为 0 到当前 Device 的 L2 Cache 总容量，可通过 [aclrtGetDeviceInfo](aclrt_get_device_info.md) 查询 `ACL_DEV_ATTR_L2_CACHE_SIZE` 获取总容量。通过 [aclrtDeviceGetLimit](aclrt_device_get_limit.md) 查询实际生效值。
- `aclrtResetDevice` 使引用计数归零并实际释放 Device 资源时，该 Device 的 L2 Cache 持久化大小恢复为 0。
