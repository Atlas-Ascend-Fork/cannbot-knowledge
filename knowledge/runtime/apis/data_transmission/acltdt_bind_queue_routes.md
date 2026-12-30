---
type: API
title: acltdtBindQueueRoutes
description: "批量绑定队列路由，全部绑定且状态正常才返回成功。禁止形成环路，不支持并发调用。"
tags:
- task.lookup
- topic.implementation.resource_lifecycle
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/17-02_shared_queue_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_tdt_queue.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/queue.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/queue_process_host.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/queue_process_ccpu.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/queue_process_sp.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/queue_process.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/queue_schedule/server/router_server.cpp
  role: implementation
source_headers:
- include/external/acl/acl_tdt_queue.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:23:35Z'
platforms:
- '950'
- a3
- a2
- '310b'
- '310p'
- '910'
---

# acltdtBindQueueRoutes

## 功能说明

批量绑定队列路由关系。

## 函数原型

```c
aclError acltdtBindQueueRoutes(acltdtQueueRouteList *qRouteList)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| qRouteList | 输入/输出 | 待绑定的队列路由关系列表。 |

## 返回值说明

全部路由关系绑定成功且状态正常时返回 0，其他情况返回非 0 值。

## 约束说明

- 路由关系不能形成环路。不支持并发调用。
- 调用失败时，`qRouteList` 中各项的状态可能未更新。如需确认实际路由关系，请调用 [acltdtQueryQueueRoutes](acltdt_query_queue_routes.md) 重新查询。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`2_advanced_features/tdt_queue/1_queue_route/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/tdt_queue/1_queue_route/main.cpp#L116)
