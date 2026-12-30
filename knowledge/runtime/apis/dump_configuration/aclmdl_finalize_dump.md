---
type: API
title: aclmdlFinalizeDump
description: Dump 去初始化，关闭 Dump 功能并释放相关资源。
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
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclmdlFinalizeDump

## 功能说明

Dump 去初始化，与 [aclmdlInitDump](aclmdl_init_dump.md) 配对使用。文件落盘场景可在同一进程再次调用 `aclmdlInitDump` 和 `aclmdlSetDump` 启用新配置。回调场景下，结束 Dump 后还需调用 `acldumpUnregCallback` 取消注册。

## 函数原型

```c
aclError aclmdlFinalizeDump()
```

## 参数说明

无

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 未执行 `aclInit` 时返回 `ACL_ERROR_UNINITIALIZE`。未执行 `aclmdlInitDump` 或已成功结束本轮 Dump 时返回 `ACL_ERROR_DUMP_NOT_RUN`。

## 最小调用示例

- [`5_performance/adump/2_model_dump_config/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/5_performance/adump/2_model_dump_config/main.cpp#L90)
