---
type: API
title: aclmdlInitDump
description: "初始化 Dump，与 aclmdlSetDump 和 aclmdlFinalizeDump 配合使用，支持将算子数据写入文件或通过回调获取。"
tags:
- task.lookup
- task.debugging
- topic.implementation.debugging
- topic.implementation.resource_lifecycle
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/18_dump_configuration.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/toolchain/dump.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt/acl_rt.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/adump/adump/host/adx_datadump_server.cpp
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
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

# aclmdlInitDump

## 功能说明

初始化 Dump。需与 [aclmdlSetDump](aclmdl_set_dump.md)、[aclopStartDumpArgs](aclop_start_dump_args.md) 或 [acldumpRegCallback](acldump_reg_callback.md) 配合使用。调用后加载的模型受 Dump 配置影响。

必须在 [aclInit](../runtime_configuration/acl_init.md) 之后、模型加载之前调用。

## 函数原型

```c
aclError aclmdlInitDump()
```

## 参数说明

无

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 配置模型、单算子或溢出 Dump 时，建议在 [aclInit](../runtime_configuration/acl_init.md) 中配置，或在 `aclInit` 成功后调用 `aclmdlInitDump` 初始化，两种方式择一使用。
- 两种方式使用不同的初始化标志。Host 侧 Dump 服务已启动时，再次初始化服务可能成功。不要依赖混用时报错，也不要据此认定支持混用。
- `aclmdlInitDump` 成功后，在 `aclmdlFinalizeDump` 前再次调用会返回 `ACL_ERROR_REPEAT_INITIALIZE`。

## 最小调用示例

- [`5_performance/adump/2_model_dump_config/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/5_performance/adump/2_model_dump_config/main.cpp#L31)
