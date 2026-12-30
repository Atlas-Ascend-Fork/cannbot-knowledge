---
type: API
title: aclrtSynchronizeDevice
description: "C++ 带超时的 Device 同步封装，阻塞 Host 当前线程，等待当前 Context 中参与同步的 Stream 完成。"
tags:
- task.lookup
- topic.implementation.synchronization
- topic.implementation.api_layer.cpp_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/26_cpp_extension_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt_api.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/device.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/context/context.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt_api.h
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

# aclrtSynchronizeDevice

## 功能说明

阻塞 Host 当前线程，等待当前 Context 中参与同步的 Stream 完成。调用成功并不保证同一 Device 上其他 Context 的任务也已完成。本接口仅适用于 C++ 程序，内部调用 `aclrtSynchronizeDeviceWithTimeout`。

## 函数原型

```cpp
aclError aclrtSynchronizeDevice(int32_t timeout)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| timeout | 输入 | 超时时间，单位为毫秒。`-1` 表示永久等待，指定时长时须传正整数，不能传 `0`。 |

## 返回值说明

返回0表示成功，返回其他值表示失败，请参见aclError。
