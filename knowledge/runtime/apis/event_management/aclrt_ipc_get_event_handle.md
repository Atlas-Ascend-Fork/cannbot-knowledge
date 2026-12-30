---
type: API
title: aclrtIpcGetEventHandle
description: "将带 ACL_EVENT_IPC 标志的 Ex Event 导出为跨进程共享句柄，用于同 Device 多进程或跨 Device 的任务同步。"
tags:
- task.lookup
- topic.implementation.cross_process
- topic.implementation.synchronization
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/07_event_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/event.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_standard_soc.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_event.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/event/ipc_event.cc
  role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
- 'a3'
- 'a2'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtIpcGetEventHandle

## 功能说明

导出本进程已创建的 IPC Event 句柄，用于跨进程任务同步。支持同 Device 多进程及跨 Device。

## 函数原型

```c
aclError aclrtIpcGetEventHandle(aclrtEvent event, aclrtIpcEventHandle *handle)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| event | 输入 | 指定 Event。仅支持 [aclrtCreateEventExWithFlag](aclrt_create_event_ex_with_flag.md) 创建、flag 为 ACL_EVENT_IPC 的 Event。 |
| handle | 输出 | 接收 IPC Event 句柄的非空指针。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 仅 950PR、A3、A2 支持，950DT 不支持。导出时还会检查驱动是否支持 `FEATURE_SVM_VMM_NORMAL_GRANULARITY`。
- 创建进程导出句柄后调用 `aclrtRecordEvent`。另一进程通过 `aclrtIpcOpenEventHandle` 获取本地 Event，调用 `aclrtStreamWaitEvent` 等待，使用结束后调用 `aclrtDestroyEvent`。
- 310p、310b、910 不支持。
- IPV350 不支持。

## 最小调用示例

- [`2_advanced_features/ipcevent/0_ipcevent/proc_a.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/ipcevent/0_ipcevent/proc_a.cpp#L58)
- [`2_advanced_features/ipcevent/1_ipcevent_multi_device/proc_a.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/ipcevent/1_ipcevent_multi_device/proc_a.cpp#L97)
