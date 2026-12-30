---
type: API
title: aclprofGetOpFlag
description: "识别订阅节点属于算子、子图还是算子线程。解析器遇到空数据指针或越界索引时返回 ACL_SUBSCRIBE_NONE。"
tags:
- task.lookup
- topic.performance.analysis
- topic.implementation.resource_query
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/19-03_subscription_to_operator_information.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_prof.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/msprofiler/prof_api_common.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/profapi/src/prof_acl_plugin.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/profimpl/adapter/src/msprofiler_acl_api.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/analyze/src/op_desc_parser.cpp
  role: implementation
source_headers:
- include/external/acl/acl_prof.h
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

# aclprofGetOpFlag

## 功能说明

获取指定节点的订阅类型标记。

## 函数原型

```c
aclprofSubscribeOpFlag aclprofGetOpFlag(const void *opInfo, size_t opInfoLen, uint32_t index)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| opInfo | 输入 | 包含算子信息的地址 |
| opInfoLen | 输入 | 算子信息长度 |
| index | 输入 | 算子索引，从 0 开始，须小于 [aclprofGetOpNum](aclprof_get_op_num.md) 成功输出的算子数量。 |

## 返回值说明

返回 `aclprofSubscribeOpFlag` 枚举。`ACL_SUBSCRIBE_OP` 表示算子，`ACL_SUBSCRIBE_SUBGRAPH` 表示子图，`ACL_SUBSCRIBE_OP_THREAD` 表示算子线程。

解析器在 `opInfo` 为空指针或索引越界时返回 `ACL_SUBSCRIBE_NONE`。未加载对应的查询函数时可能返回 0，与 `ACL_SUBSCRIBE_OP` 的值相同。
