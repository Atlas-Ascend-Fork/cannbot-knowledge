---
type: API
title: aclopStopDumpArgs
description: 关闭算子信息统计功能，与 aclopStartDumpArgs 配对使用。
tags:
- task.lookup
- task.debugging
- topic.implementation.debugging
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/18_dump_configuration.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_dump.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/adump/adump/manage/adump_api_platform.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/adump/adump/manage/dump_manager/dump_manager.cpp
  role: implementation
source_headers:
- include/external/acl/acl_dump.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:39:40Z'
platforms:
- '950'
- a3
- a2
- '910'
---

# aclopStopDumpArgs

## 功能说明

关闭算子信息统计功能。与 [aclopStartDumpArgs](aclop_start_dump_args.md) 配对使用，统计文件输出到开启时指定的目录。

## 函数原型

```c
aclError aclopStopDumpArgs(uint32_t dumpType)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| dumpType | 输入 | Dump 类型，当前仅支持 ACL_OP_DUMP_OP_AICORE_ARGS |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 仅支持单算子 API 执行场景，例如 `aclnn` 前缀的接口。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`5_performance/adump/0_adump_args/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/5_performance/adump/0_adump_args/main.cpp#L117)
