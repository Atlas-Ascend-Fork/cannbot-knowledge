---
type: API
title: aclrtCreateEvent
description: "C++ 双参数重载，调用 aclrtCreateEventExWithFlag。可用于计时、同步、进度跟踪或 IPC，IPC 标志须单独使用。"
tags:
- task.lookup
- topic.implementation.resource_lifecycle
- topic.implementation.cross_process
- topic.implementation.api_layer.cpp_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/26_cpp_extension_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt_api.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/07_event_management.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/event.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt_api.h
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

# aclrtCreateEvent

## 功能说明

创建带 flag 的 Event。普通 Event 的创建数量不受硬件 Event 数量限制，支持的标志组合见参数说明。
本接口为封装接口，仅适用于C++程序，接口内部调用C接口aclrtCreateEventExWithFlag。

## 函数原型

```cpp
aclError aclrtCreateEvent(aclrtEvent *event, uint32_t flag)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| event | 输出 | Event的指针。类型定义请参见aclrtEvent。 |
| flag | 输入 | Event指针的flag。<br>flag为bitmap，支持将flag设置为单个宏、或者对多个宏进行或操作。<br>当前支持将flag设置为如下宏：<br>  - ACL_EVENT_TIME_LINE：使用该bit表示创建的Event需要记录时间戳信息。注意：使用时间戳功能会影响Event相关接口的性能。<br>  - ACL_EVENT_SYNC：使用该bit表示创建的Event支持多Stream间的同步。<br>  - ACL_EVENT_CAPTURE_STREAM_PROGRESS：使用该bit表示创建的Event用于跟踪stream的任务执行进度。<br>  - ACL_EVENT_IPC：使用该bit表示创建的Event用于进程间通信，详细说明请参见aclrtIpcGetEventHandle。注意：Ascend 950DT上不支持使用本flag创建Event；本flag不支持与其他flag进行位或操作；本flag创建出来的Event不支持在以下接口或场景中使用：aclrtResetEvent、aclrtQueryEvent、aclrtQueryEventWaitStatus、aclrtEventElapsedTime、aclrtEventGetTimestamp、aclrtGetEventId、模型捕获场景（参见aclmdlRICaptureBegin中的说明），否则返回报错。<br><br><br>宏的定义如下：<br>#define ACL_EVENT_TIME_LINE 0x00000008U<br>#define ACL_EVENT_SYNC 0x00000001U<br>#define ACL_EVENT_CAPTURE_STREAM_PROGRESS 0x00000002U<br>#define ACL_EVENT_IPC 0x00000040U |

## 返回值说明

返回0表示成功，返回其他值表示失败，请参见aclError。

## 约束说明

约束与 C 接口 [aclrtCreateEventExWithFlag](../event_management/aclrt_create_event_ex_with_flag.md) 一致。

- 不支持 `aclrtResetEvent`、`aclrtQueryEvent` 和 `aclrtQueryEventWaitStatus`。
- 普通跨 Stream 等待需包含 `ACL_EVENT_SYNC`，Record 时按需申请硬件资源，可能阻塞。IPC 同步需通过 `aclrtIpcGetEventHandle` 导出句柄，由另一进程打开后等待。
- Hisilicon5162A 不支持 `ACL_EVENT_IPC`。
