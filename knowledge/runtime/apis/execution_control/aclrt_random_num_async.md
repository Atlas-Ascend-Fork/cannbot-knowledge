---
type: API
title: aclrtRandomNumAsync
description: 下发并执行随机数生成任务。异步接口。
tags:
- task.lookup
- topic.compute.random_sampling
- topic.implementation.api_layer.c_api
status: stable
sources:
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/12_execution_control.md
    role: primary
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
    role: header
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/kernel.cpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/random_num_task.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-04_Structs.md
    role: supporting
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- 'a3'
- 'a2'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtRandomNumAsync

## 功能说明

下发并执行随机数生成任务。异步接口。

- 检查 `taskInfo` 非空及 `dataType` 可映射后，将任务信息复制到本地 `rtRandomNumTaskInfo_t`。复制失败返回 `ACL_ERROR_FAILURE`。仅转换副本中的 `dataType`，随后调用 `rtsLaunchRandomNumTask`。

## 函数原型

```c
aclError aclrtRandomNumAsync(const aclrtRandomNumTaskInfo *taskInfo, const aclrtStream stream, void *reserve)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| taskInfo | 输入 | 随机数生成任务信息。 |
| stream | 输入 | 执行随机数生成任务的Stream。 |
| reserve | 输入 | 预留参数，当前固定传NULL。 |

## 返回值说明

返回0表示成功，其他值表示失败。

## 约束说明

- `randomResultAddr` 和 `randomCounterAddr` 须指向预先申请的 Device 内存。将偏移量写入 `randomCounterAddr` 指向的内存，预留字段 `rsv` 置 0。
- Dropout bitmask、正态分布和截断正态分布支持 `ACL_BF16`、`ACL_FLOAT16`、`ACL_FLOAT`。均匀分布还支持 `ACL_INT32`、`ACL_INT64`、`ACL_UINT32`、`ACL_UINT64`。

## 最小调用示例

- [`2_advanced_features/built_in_task/1_random_num_task/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/built_in_task/1_random_num_task/main.cpp#L182)
