---
type: API
title: aclrtGetRunMode
description: "获取当前 AI 软件栈的运行模式，区分 ACL_HOST 与 ACL_DEVICE。Ascend 950、A3、A2 仅返回 ACL_HOST。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver.cc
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

# aclrtGetRunMode

## 功能说明

获取当前 AI 软件栈的运行模式。驱动运行模式为 `RT_RUN_MODE_OFFLINE` 或 `RT_RUN_MODE_AICPU_SCHED` 时，返回的模式为 `ACL_DEVICE`，其余模式对应 `ACL_HOST`。

## 函数原型

```c
aclError aclrtGetRunMode(aclrtRunMode *runMode);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| runMode | 输出 | 接收运行模式的指针，不能为空。取值为 `ACL_DEVICE`（0）或 `ACL_HOST`（1）。 |

## 返回值说明

返回 0 表示查询成功。`runMode` 为空指针时返回 `ACL_ERROR_INVALID_PARAM`，其他非 0 值也表示失败。

## 约束说明

- Ascend 950、Atlas A3 和 Atlas A2 系列产品不支持 `ACL_DEVICE`，查询成功时只会得到 `ACL_HOST`，无需编写 Device 侧分支。
- 查询不依赖当前 Context，无需先调用 [aclrtSetDevice](aclrt_set_device.md)。仅在接口返回成功后使用输出值。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`0_quickstart/1_error_handling/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/1_error_handling/main.cpp#L57)
- [`0_quickstart/2_system_info/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/2_system_info/main.cpp#L52)
- [`1_basic_features/device/1_device_multi_thread/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/device/1_device_multi_thread/main.cpp#L43)
