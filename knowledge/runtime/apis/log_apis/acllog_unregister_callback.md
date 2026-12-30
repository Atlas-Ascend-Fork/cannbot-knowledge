---
type: API
title: acllogUnregisterCallback
description: "注销设备 plog 日志回调。注销成功后新的分发不再选中该回调，已复制到分发列表的回调仍可能执行。"
tags:
- task.lookup
- task.debugging
- topic.implementation.debugging
- topic.implementation.callback
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/23_log_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/dfx/base/acl_log.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/log/liblog/slog/plog/plog_api.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/log/liblog/slog/plog/plog_callback.cpp
  role: implementation
source_headers:
- include/dfx/base/acl_log.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T07:44:03Z'
platforms:
- '950'
- 'a3'
- 'a2'
---

# acllogUnregisterCallback

## 功能说明

取消注册设备 plog 日志回调函数。注销成功后，新的日志分发不会再选中该回调。

## 函数原型

```c
int32_t acllogUnregisterCallback(acllogCallbackHandle callback)
```

## 参数说明

| 参数 | 输入/输出 | 说明 |
| --- | --- | --- |
| callback | 输入 | [acllogRegisterCallback](acllog_register_callback.md) 返回的回调句柄 |

## 返回值说明

返回 0 表示成功，返回 -1 表示失败，例如句柄无效或未注册。

## 约束说明

分发线程会在锁内复制回调列表，再解锁执行回调。注销前已复制的回调可能在注销返回后才开始执行。请确认这些回调全部执行完毕后再释放 `userData`。
