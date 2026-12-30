---
type: API
title: aclrtPersistentTaskClean
description: "清理 ACL_STREAM_PERSISTENT 流中的任务并保留 Stream，供后续重新下发任务，不用于普通流。"
tags:
- task.lookup
- topic.implementation.resource_lifecycle
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/06_stream_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/stream.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_standard_soc.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error_standard_soc.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream_david.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/15_model_running_instance_management.md
  role: supporting
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:39:13Z"
platforms:
- '950'
- 'a3'
- 'a2'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtPersistentTaskClean

## 功能说明

清理 ACL_STREAM_PERSISTENT 类型的 Stream 上的任务，适用于不删除该类型 Stream 的情况下重新下发任务的场景。

## 函数原型

```c
aclError aclrtPersistentTaskClean(aclrtStream stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输入 | 指定 Stream。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 仅 950、A3、A2 支持。
- 仅支持通过 [aclrtCreateStreamWithConfig](aclrt_create_stream_with_config.md) 创建的 `ACL_STREAM_PERSISTENT` 类型的 Stream。Stream 须已绑定模型且模型已加载完成，不支持 [条件子图](../model_running_instance_management/aclmdl_ri_add_cond_task.md) 关联的 Stream。
- 调用前须确保该 Stream 对应的 Device 侧任务队列（SQ）已禁用，否则接口返回失败。
- IPV350 不支持。
