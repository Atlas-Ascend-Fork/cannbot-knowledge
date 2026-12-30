---
type: API
title: aclrtGetDevice
description: "获取当前用户 Device ID。优先使用当前 Context，未取得有效 Context 时可回退到进程配置的默认 Device。"
tags:
- task.lookup
- topic.implementation.resource_query
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/04_device_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/device.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_device.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/runtime.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/runtime.hpp
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/acl.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/02_initialization_and_deinitialization.md
  role: supporting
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

# aclrtGetDevice

## 功能说明

获取当前使用的用户 Device ID。优先读取当前线程有效 Context 对应的设备编号。未取得有效 Context 时，若进程配置了默认 Device，则将其驱动编号转换为用户编号后返回。

## 函数原型

```c
aclError aclrtGetDevice(int32_t *deviceId);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| deviceId | 输出 | Device ID 的指针，由接口写入。 |

## 返回值说明

返回 0 表示成功。`deviceId` 为空指针时返回 `ACL_ERROR_INVALID_PARAM`。未取得有效 Context 且未配置默认 Device 时返回 `ACL_ERROR_RT_CONTEXT_NULL`。设备编号转换失败时返回相应错误。

## 约束说明

- 可通过 [aclrtSetDevice](aclrt_set_device.md) 指定当前线程的 Device。进程的默认设备可通过 `aclInit` 配置中的 `defaultDevice` 指定。
- 设置 `ASCEND_RT_VISIBLE_DEVICES` 后，返回可见设备重排后的用户编号，不能直接当作驱动 Device ID 使用。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`0_quickstart/5_runtime_lifecycle_callbacks/0_reference_counted_plugin_lifecycle/plugin_lifecycle.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/5_runtime_lifecycle_callbacks/0_reference_counted_plugin_lifecycle/plugin_lifecycle.cpp#L106)
- [`6_scenarios/image_processing/0_watershed_image_staging/watershed_image_staging.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/6_scenarios/image_processing/0_watershed_image_staging/watershed_image_staging.cpp#L78)
