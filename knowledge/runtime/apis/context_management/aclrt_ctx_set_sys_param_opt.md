---
type: API
title: aclrtCtxSetSysParamOpt
description: "设置当前 Context 的系统参数，设置成功后也会更新对应的进程级参数。"
tags:
- task.lookup
- topic.implementation
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/05_context_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-02_Enumerations.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_base_rt.h
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/context.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_rt_config.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_rt_config.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/context/context.cc
  role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T01:33:10Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtCtxSetSysParamOpt

## 功能说明

设置当前 Context 中的系统参数值。同一参数多次设置时，以最后一次成功设置的值为准。

设置成功后，也会更新对应的进程级参数。调用 [aclrtSetSysParamOpt](../runtime_configuration/aclrt_set_sys_param_opt.md) 修改进程级参数时，当前 Context 中的参数值保持不变。

## 函数原型

```c
aclError aclrtCtxSetSysParamOpt(aclSysParamOpt opt, int64_t value)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| opt | 输入 | 系统参数（`aclSysParamOpt`），支持 `ACL_OPT_DETERMINISTIC`（确定性计算）、`ACL_OPT_ENABLE_DEBUG_KERNEL`（内存访问越界检测）和 `ACL_OPT_STRONG_CONSISTENCY`（已废弃）。 |
| value | 输入 | 系统参数值。`ACL_OPT_DETERMINISTIC` 取值为 `0`、`1`、`2` 或 `3`，其余两项取值为 `0` 或 `1`。 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 `aclError`。传入无效的 `opt` 时，返回 `ACL_ERROR_INVALID_PARAM`。

## 约束说明

- 当前 Context 中的参数未设置时，即使已设置对应的进程级参数，调用 [aclrtCtxGetSysParamOpt](aclrt_ctx_get_sys_param_opt.md) 查询该参数仍会失败。
- `ACL_OPT_STRONG_CONSISTENCY` 自 CANN 9.2.0 起已废弃。需要强一致性计算时，建议将 `ACL_OPT_DETERMINISTIC` 设为 `2`。
- `ACL_OPT_ENABLE_KERNEL_EARLY_START` 为预留值，本接口不支持该选项。
- IPV350 和 Hisilicon5162A 不支持本接口。
