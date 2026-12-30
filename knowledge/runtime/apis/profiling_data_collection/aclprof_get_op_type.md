---
type: API
title: aclprofGetOpType
description: "读取指定算子类型名称。按 aclprofGetOpTypeLen 输出的字节数分配缓冲区，长度包含末尾空字符。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/profimpl/adapter/src/msprofiler_acl_api.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/analyze/src/op_desc_parser.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/profapi/src/prof_acl_plugin.cpp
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

# aclprofGetOpType

## 功能说明

按索引获取算子类型名称。

## 函数原型

```c
aclError aclprofGetOpType(const void *opInfo, size_t opInfoLen, uint32_t index, char *opType, size_t opTypeLen)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| opInfo | 输入 | 包含算子信息的地址 |
| opInfoLen | 输入 | 算子信息长度 |
| index | 输入 | 算子索引，从 0 开始，须小于 [aclprofGetOpNum](aclprof_get_op_num.md) 成功输出的算子数量。 |
| opType | 输出 | 接收算子类型名称的缓冲区。 |
| opTypeLen | 输入 | 缓冲区大小，单位为字节。传入 [aclprofGetOpTypeLen](aclprof_get_op_type_len.md) 成功写入的长度，包含末尾空字符。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 对应的长度查询接口返回 `aclError`。先将长度变量置 0，确认查询成功且输出长度大于 0，再按该长度分配缓冲区并原样传入。空间不足可能导致报错或内容截断。
- 成功读取后，对应的算子类型名称缓存项会被移除。如需重复使用，请保存本次结果。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`5_performance/profiling/2_subscribe_model/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/5_performance/profiling/2_subscribe_model/main.cpp#L38)
