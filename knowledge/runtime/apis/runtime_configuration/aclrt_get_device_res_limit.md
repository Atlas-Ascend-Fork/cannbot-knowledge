---
type: API
title: aclrtGetDeviceResLimit
description: 获取当前进程的 Device 资源限制。未设置时返回 AI 处理器硬件默认的限制值。
tags:
- task.lookup
- topic.implementation.resource_query
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/03_runtime_configuration.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/device.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_rt_config.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_rt_config.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/device/raw_device_res.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:04:10Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---
# aclrtGetDeviceResLimit

## 功能说明

获取当前进程的 Device 资源限制。若未调用 `aclrtSetDeviceResLimit` 设置，获取到的是 AI 处理器硬件默认的资源限制。

内部行为（固定 commit `26da5db6` 源码结论，不构成跨版本承诺）：
- `aclrtGetDeviceResLimitImpl`（device.cpp:463）对 value 做空指针校验，通过 `rtsGetDeviceResLimit(deviceId, static_cast<rtDevResLimitType_t>(type), value)` 读取。

## 函数原型

```c
aclError aclrtGetDeviceResLimit(int32_t deviceId, aclrtDevResLimitType type, uint32_t* value);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| deviceId | 输入 | Device ID，取值范围 [0, 可用 Device 数 - 1]。 |
| type | 输入 | 资源类型，参见 aclrtDevResLimitType。 |
| value | 输出 | 资源限制的大小。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。常见失败场景如下。

| 内部错误 | 触发点 | 调用方处理 |
| --- | --- | --- |
| `ACL_ERROR_INVALID_PARAM` | value 为空指针 | 提供有效的输出指针 |
| `ACL_GET_ERRCODE_RTS(rtErr)` | RTS 层查询失败（deviceId 非法等） | 检查 deviceId 范围 |

## 约束说明

- 应在 [aclrtSetDevice](../device_management/aclrt_set_device.md) 之后调用。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`1_basic_features/device/1_device_multi_thread/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/device/1_device_multi_thread/main.cpp#L112)
- [`2_advanced_features/kernel/1_launch_kernel_with_reslimit/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/kernel/1_launch_kernel_with_reslimit/main.cpp#L34)
