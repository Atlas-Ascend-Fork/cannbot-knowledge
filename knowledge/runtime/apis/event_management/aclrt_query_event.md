---
type: API
title: aclrtQueryEvent（废弃）
description: "旧版 Event 完成状态查询，查询同一线程 Record 的 Event；已于 CANN 8.5.0 标记废弃，推荐改用 aclrtQueryEventStatus。"
tags:
- task.lookup
- topic.implementation.resource_query
- topic.implementation.api_layer.c_api
- topic.quality.compatibility.deprecation
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/07_event_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/event.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_event.cc
  role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtQueryEvent（废弃）

**须知：本接口自 CANN 8.5.0 起标记为废弃，请使用 [aclrtQueryEventStatus](aclrt_query_event_status.md) 接口。**

## 功能说明

查询与本接口在同一线程中的 [aclrtRecordEvent](aclrt_record_event.md) 所记录的 Event 是否执行完成。

- 委托 `rtEventQuery(event)` 到 RTS 层。RT_ERROR_NONE→ACL_EVENT_STATUS_COMPLETE；ACL_ERROR_RT_EVENT_NOT_COMPLETE→ACL_EVENT_STATUS_NOT_READY。

## 函数原型

```c
aclError aclrtQueryEvent(aclrtEvent event, aclrtEventStatus *status)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| event | 输入 | 待查询的 Event。 |
| status | 输出 | Event 状态（aclrtEventStatus）。 |

## 返回值说明

返回 0 表示查询成功。Event 尚未完成时也返回 0，需根据 `status` 判断完成状态。

## 约束说明

- `event` 和 `status` 均不能为空。不支持查询通过 `aclrtCreateEventExWithFlag` 创建的 Event、带 `ACL_EVENT_EXTERNAL` 标志的 Event 或正在捕获的 Event。
- IPV350 不支持。
