---
type: API
title: aclrtTaskUpdateAsync
description: "异步刷新模型绑定流中的指定任务；taskStream 与 taskId 标识待刷新任务，execStream 指定执行刷新任务的流。"
tags:
- task.lookup
- topic.graph_execution
- topic.implementation.api_layer.c_api
status: stable
sources:
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/12_execution_control.md
    role: primary
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
    role: header
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/kernel.cpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_standard_soc.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/config/950/dev_info_reg.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/pkg_inc/runtime/runtime/rts/rts_model.h
    role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:39:13Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310p'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtTaskUpdateAsync

## 功能说明

刷新目标任务的信息。异步接口。

## 函数原型

```c
aclError aclrtTaskUpdateAsync(aclrtStream taskStream, uint32_t taskId, aclrtTaskUpdateInfo *info, aclrtStream execStream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| taskStream | 输入 | 目标任务所在的Stream。仅支持与模型绑定过的Stream。 |
| taskId | 输入 | 目标任务ID，可通过 [aclrtGetThreadLastTaskId](aclrt_get_thread_last_task_id.md) 获取。 |
| info | 输入 | 配置信息：aclrtTaskUpdateInfo。 |
| execStream | 输入 | 执行刷新任务的Stream。 |

## 返回值说明

返回0表示成功，其他值表示失败。

## 约束说明

Ascend 950PR 和 950DT 系列产品不支持更新随机数生成任务（`ACL_RT_UPDATE_RANDOM_TASK`）。
