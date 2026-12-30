---
type: API
title: aclrtSetDevice
description: "为当前线程指定 Device 并绑定默认 Context。普通 aclrtResetDevice 按调用次数配对，强制重置可一次释放。"
tags:
- task.lookup
- topic.implementation.resource_lifecycle
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/04_device_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/device.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/runtime.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-14T00:00:00Z'
updated_at: '2026-12-25T08:39:40Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclrtSetDevice

## 功能说明

为当前线程指定运算 Device，绑定该 Device 的默认 Context 和默认 Stream。不同线程可以共享同一 Device 的默认 Context。成功调用后，当前线程此前显式设置的 Context 绑定会被替换。

## 函数原型

```c
aclError aclrtSetDevice(int32_t deviceId);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| deviceId | 输入 | Device ID，取值范围 [0, 可见 Device 数)。设置 `ASCEND_RT_VISIBLE_DEVICES` 时按可见集合重排后的用户编号解释。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。以下为排查时可见的内部错误。

| 内部错误 | 触发条件 |
| --- | --- |
| `RT_ERROR_DEVICE_ID` | 用户 Device ID 转换或范围检查失败。 |
| `RT_ERROR_DEVICE_RETAIN` | 获取或初始化默认 Context 失败。 |
| `RT_ERROR_CONTEXT_DEFAULT_STREAM_NULL` | 默认 Stream 不存在。此时已写入默认 Context 引用，但尚未清除原有的显式 Context 绑定。 |

## 约束说明

- 每次成功调用都会增加默认 Context 的引用计数。普通 [aclrtResetDevice](aclrt_reset_device.md) 须按次数配对，使用 [aclrtResetDeviceForce](aclrt_reset_device_force.md) 可一次强制释放。
- 多线程共享默认 Context 时，应在所有使用方完成任务后再释放。释放后不得继续使用旧句柄。
- 多 TS 场景下，Runtime 按实际参与的 TS 管理引用，哨兵模式会跳过 TSC。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`0_quickstart/0_hello_cann/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/0_hello_cann/main.cpp#L96)
- [`0_quickstart/1_error_handling/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/1_error_handling/main.cpp#L52)
- [`0_quickstart/3_cross_version/0_runtime_compatibility/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/3_cross_version/0_runtime_compatibility/main.cpp#L85)

## 配套 API 与常见组合

- [aclrtResetDevice](aclrt_reset_device.md)——与本接口按次数配对，Set N 次需 Reset N 次，计数归零才释放默认 Context
- [aclrtResetDeviceForce](aclrt_reset_device_force.md)——需要一次清空引用计数强制释放时，用强制变体替代按计数 Reset
- [aclrtGetDevice](aclrt_get_device.md)——查询当前线程已绑定的 Device ID；该线程绑定不跨线程继承
