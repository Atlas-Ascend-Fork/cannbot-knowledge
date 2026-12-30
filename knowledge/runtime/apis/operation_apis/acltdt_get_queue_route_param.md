---
type: API
title: acltdtGetQueueRouteParam
description: 获取队列路由配置的相关信息，例如源队列ID、目标队列ID等。
tags:
- task.lookup
- topic.implementation.resource_query
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-03_Operation_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_tdt_queue.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/queue.cpp
  role: implementation
source_headers:
- include/external/acl/acl_tdt_queue.h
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

# acltdtGetQueueRouteParam

## 功能说明

获取队列路由配置的相关信息，例如源队列ID、目标队列ID等。

`route`、`paramRetSize` 和 `param` 均不能为空。

## 函数原型

```c
aclError acltdtGetQueueRouteParam(const acltdtQueueRoute *route, acltdtQueueRouteParamType type, size_t len, size_t *paramRetSize, void *param)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | :---: | --- |
| route | 输入 | 队列路由配置信息的指针。<br>需提前调用[acltdtCreateQueueRoute](acltdt_create_queue_route.md)接口创建acltdtQueueRoute类型的数据。 |
| type | 输入 | 可查询源队列 ID（`ACL_TDT_QUEUE_ROUTE_SRC_UINT32`）、目标队列 ID（`ACL_TDT_QUEUE_ROUTE_DST_UINT32`）或状态（`ACL_TDT_QUEUE_ROUTE_STATUS_INT32`）。 |
| len | 输入 | 参数值的字节数。<br>type取值的枚举名以_UINT32或_INT32结尾，此处固定配置为4。 |
| paramRetSize | 输出 | 实际返回的参数值字节数的指针。 |
| param | 输出 | 指向参数值的指针。 |

## 返回值说明

返回0表示成功，返回其他值表示失败，请参见aclError。

## 最小调用示例

- [`2_advanced_features/tdt_queue/1_queue_route/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/tdt_queue/1_queue_route/main.cpp#L148)
