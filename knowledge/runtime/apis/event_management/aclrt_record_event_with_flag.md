---
type: API
title: aclrtRecordEventWithFlag
description: "记录 Stream 的 Event 完成点并指定 flag；EXTERNAL 用于图捕获场景，DEFAULT 沿用普通 Record 行为。"
tags:
- task.lookup
- topic.implementation.synchronization
- topic.graph_execution
- topic.implementation.api_layer.c_api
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc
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

# aclrtRecordEventWithFlag

## 功能说明

异步地在指定 Stream 中记录一个 Event。在 [aclrtRecordEvent](aclrt_record_event.md) 基础上支持 flag，用于图捕获场景（ACL_EVENT_RECORD_EXTERNAL）。

- flag=ACL_EVENT_RECORD_DEFAULT 时直接调用 `aclrtRecordEventImpl`；flag=ACL_EVENT_RECORD_EXTERNAL 时委托 `rtEventRecordWithFlag(event, stream, flag)` 到 RTS 层。

## 函数原型

```c
aclError aclrtRecordEventWithFlag(aclrtEvent event, aclrtStream stream, uint32_t flag)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| event | 输入 | 待记录的非空 Event。 |
| stream | 输入 | 指定 Stream。 |
| flag | 输入 | 记录动作行为：ACL_EVENT_RECORD_DEFAULT(0x00) 或 ACL_EVENT_RECORD_EXTERNAL(0x01)。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 仅 950、A3、A2 支持。
- `ACL_EVENT_RECORD_EXTERNAL` 仅用于正在捕获的 Stream，使记录的事件对图外可见，不支持在子图中使用。
- EXTERNAL 只支持通过 `aclrtCreateEventExWithFlag` 创建的 Event，创建标志必须为 `ACL_EVENT_SYNC` 或 `ACL_EVENT_SYNC | ACL_EVENT_TIME_LINE`。后一种组合还要求 TS 固件支持 `TS_FEATURE_SQ_DYNAMIC_ENABLE_CQE`。
- 同一张图捕获期间，同一个 Event 只能下发一次 EXTERNAL Record 或 EXTERNAL Wait，二者不能同时下发。
- 同一 Event 的 Record 标志不能在 DEFAULT 和 EXTERNAL 间切换。通过前置校验后，Runtime 在实际记录前绑定标志，之后记录失败也不解除绑定。

## 最小调用示例

- [`2_advanced_features/model_ri/4_model_sync_external/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/model_ri/4_model_sync_external/main.cpp#L104)
