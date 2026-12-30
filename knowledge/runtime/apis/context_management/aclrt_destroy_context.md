---
type: API
title: aclrtDestroyContext
description: "销毁显式创建的 Context，建议调用前先同步其 Stream；默认 Context 应通过 aclrtResetDevice 释放。"
tags:
- task.lookup
- topic.implementation.resource_lifecycle
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/05_context_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/context.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:04:10Z'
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

# aclrtDestroyContext

## 功能说明

销毁通过 [aclrtCreateContext](aclrt_create_context.md) 创建的 Context。不能销毁默认 Context。

内部行为 （固定 commit `26da5db6` 源码结论）：

- 委托 `rtCtxDestroyEx(context)` 到 RTS 层；对有效的显式 Context，RTS 调用 `TearDown` 释放资源，成功后标记并尝试删除 Context 对象。

## 函数原型

```c
aclError aclrtDestroyContext(aclrtContext context)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| context | 输入 | 待销毁的 Context。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 只能销毁通过 [aclrtCreateContext](aclrt_create_context.md) 显式创建的 Context。默认 Context 通过 [aclrtResetDevice](../device_management/aclrt_reset_device.md) 释放。
- 建议在销毁前先同步该 Context 下的 Stream。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`1_basic_features/context/0_context_query/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/context/0_context_query/main.cpp#L26)
- [`1_basic_features/event/0_event_status/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/event/0_event_status/main.cpp#L69)
- [`1_basic_features/event/1_event_timestamp/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/event/1_event_timestamp/main.cpp#L92)
