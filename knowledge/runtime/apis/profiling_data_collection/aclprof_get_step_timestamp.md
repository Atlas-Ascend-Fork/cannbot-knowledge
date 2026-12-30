---
type: API
title: aclprofGetStepTimestamp
description: "在单算子模型训练中标记迭代开始或结束，供 Profiling 解析迭代。同一个 stepInfo 的开始和结束标记各只能设置一次。"
tags:
- task.lookup
- topic.performance.analysis
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/19-04_setting_Iteration_time_in_pytorch_scenarios.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_prof.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/msprofiler/prof_acl_core.cpp
  role: implementation
source_headers:
- include/external/acl/acl_prof.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T07:44:03Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclprofGetStepTimestamp

## 功能说明

利用单算子模型执行接口实现训练的场景下，标记迭代开始与结束时间，为 Profiling 解析提供迭代标识。

## 函数原型

```c
aclError aclprofGetStepTimestamp(aclprofStepInfo* stepInfo, aclprofStepTag tag, aclrtStream stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| stepInfo | 输入 | 迭代信息，通过 [aclprofCreateStepInfo](../operation_apis/aclprof_create_step_info.md) 创建 |
| tag | 输入 | ACL_STEP_START（开始）或 ACL_STEP_END（结束） |
| stream | 输入 | 指定 Stream |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

同一个 `stepInfo` 上，`ACL_STEP_START` 和 `ACL_STEP_END` 各只能标记一次。重复标记相同的 `tag` 会返回 `ACL_ERROR_INVALID_PARAM`。

## 最小调用示例

- [`5_performance/profiling/1_msproftx/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/5_performance/profiling/1_msproftx/main.cpp#L95)
