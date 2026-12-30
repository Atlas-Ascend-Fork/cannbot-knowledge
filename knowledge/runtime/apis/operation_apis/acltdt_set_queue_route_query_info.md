---
type: API
title: acltdtSetQueueRouteQueryInfo
description: "设置队列路由查询条件。按查询模式枚举或源、目的队列 ID 的实际类型填写参数长度。"
tags:
- task.lookup
- topic.implementation
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-03_Operation_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_tdt_queue.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/queue.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-02_Enumerations.md
  role: supporting
source_headers:
- include/external/acl/acl_tdt_queue.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T10:29:11Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# acltdtSetQueueRouteQueryInfo

## 功能说明

设置路由关系查询条件。

## 函数原型

```c
aclError acltdtSetQueueRouteQueryInfo(acltdtQueueRouteQueryInfo *param, acltdtQueueRouteQueryInfoParamType type, size_t len, const void *value)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | :---: | --- |
| param | 输入&输出 | 通过 [acltdtCreateQueueRouteQueryInfo](acltdt_create_queue_route_query_info.md) 创建的查询条件对象，不能为空。 |
| type | 输入 | 指定查询模式、源队列 ID 或目的队列 ID，类型为 `acltdtQueueRouteQueryInfoParamType`。 |
| len | 输入 | `value` 所指参数的大小，单位为字节，按下表传入。 |
| value | 输入 | 指向待设置参数值的非空指针。 |

| type | len |
| --- | --- |
| `ACL_TDT_QUEUE_ROUTE_QUERY_MODE_ENUM` | `sizeof(acltdtQueueRouteQueryMode)` |
| `ACL_TDT_QUEUE_ROUTE_QUERY_SRC_ID_UINT32` | `sizeof(uint32_t)` |
| `ACL_TDT_QUEUE_ROUTE_QUERY_DST_ID_UINT32` | `sizeof(uint32_t)` |

## 返回值说明

返回0表示成功，返回其他值表示失败，请参见aclError。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`2_advanced_features/tdt_queue/1_queue_route/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/tdt_queue/1_queue_route/main.cpp#L129)
