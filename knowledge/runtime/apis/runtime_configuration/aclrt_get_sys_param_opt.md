---
type: API
title: aclrtGetSysParamOpt
description: "查询当前进程的运行时参数。非预留参数未设置时，查询成功，默认值为 0。"
tags:
- task.lookup
- topic.implementation.resource_query
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/03_runtime_configuration.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-02_Enumerations.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_base_rt.h
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/02_initialization_and_deinitialization.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/context.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_rt_config.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/pkg_inc/runtime/runtime/base.h
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T01:33:10Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---
# aclrtGetSysParamOpt

## 功能说明

获取当前进程中指定运行时参数的值。

非预留参数未设置时，查询成功，`*value` 为默认值 `0`。调用 [aclrtSetSysParamOpt](aclrt_set_sys_param_opt.md) 设置参数后，可通过本接口查询该参数的当前值。

## 函数原型

```c
aclError aclrtGetSysParamOpt(aclSysParamOpt opt, int64_t *value);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| opt | 输入 | 运行时参数，如确定性计算（`ACL_OPT_DETERMINISTIC`）或内存访问越界检测（`ACL_OPT_ENABLE_DEBUG_KERNEL`），参见 `aclSysParamOpt`。 |
| value | 输出 | 存放当前进程中该参数值的指针，不能为空。 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 `aclError`。

## 约束说明

- 本接口应在 [aclInit](acl_init.md) 之后调用。
- 调用 [aclrtCtxSetSysParamOpt](../context_management/aclrt_ctx_set_sys_param_opt.md) 成功后，本接口也能读到更新后的进程级参数值。
- `ACL_OPT_STRONG_CONSISTENCY` 自 CANN 9.2.0 起已废弃。需要强一致性计算时，建议将 `ACL_OPT_DETERMINISTIC` 设为 `2`。
- `ACL_OPT_ENABLE_KERNEL_EARLY_START` 为预留值。
- IPV350 和 Hisilicon5162A 不支持本接口。
