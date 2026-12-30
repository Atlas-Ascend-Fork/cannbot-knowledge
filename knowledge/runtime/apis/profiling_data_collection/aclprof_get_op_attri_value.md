---
type: API
title: aclprofGetOpAttriValue
description: "查询算子线程节点的线程 ID 属性。返回共享存储中的字符串，判空后应及时复制。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/profapi/src/prof_inner_api.cpp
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

# aclprofGetOpAttriValue

## 功能说明

从算子订阅信息中读取指定节点的属性。当前仅支持查询 `ACL_SUBSCRIBE_OP_THREAD` 节点的线程 ID。

## 函数原型

```c
const char *aclprofGetOpAttriValue(const void *opInfo, size_t opInfoLen, uint32_t index, aclprofSubscribeOpAttri attri)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| opInfo | 输入 | 包含算子信息的地址 |
| opInfoLen | 输入 | 算子信息长度 |
| index | 输入 | 算子索引，从 0 开始，须小于 [aclprofGetOpNum](aclprof_get_op_num.md) 成功输出的算子数量。 |
| attri | 输入 | 指定 `ACL_SUBSCRIBE_ATTRI_THREADID` 获取线程 ID。 |

## 返回值说明

成功时返回属性值字符串指针。节点类型不匹配、属性不支持或查询失败时可能返回 `NULL`。

## 约束说明

可先用 [aclprofGetOpFlag](aclprof_get_op_flag.md) 确认节点类型。返回的字符串使用共享存储，后续查询可能覆盖该内容。检查指针非空后，应及时复制需要保留的字符串。
