---
type: API
title: aclprofMarkEx
description: "向 Stream 下发打点任务，关联 Host 与 Device 打点。消息最多 127 个字符，msgLen 按字节计算。"
tags:
- task.lookup
- topic.performance.analysis
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/19-02_msproftx_extension_apis.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_prof.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/msprofiler/prof_acl_core.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/profapi/src/prof_tx_plugin.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/profimpl/adapter/src/msproftx_adaptor.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/msprof/collector/dvvp/msprof/msproftx/src/msprof_tx_manager.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/pkg_inc/profiling/prof_common.h
  role: supporting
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

# aclprofMarkEx

## 功能说明

向指定 Stream 下发带字符串的打点任务，关联 Host 侧和 Device 侧的打点任务。

## 函数原型

```c
aclError aclprofMarkEx(const char *msg, size_t msgLen, aclrtStream stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| msg | 输入 | 以空字符结尾的非空字符串，最多 127 个字符。 |
| msgLen | 输入 | 传入 `strlen(msg)`，单位为字节，不含末尾空字符。 |
| stream | 输入 | 执行打点任务的 Stream，不能为空。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

消息须满足 127 个字符的接口上限。Profiling 已初始化时还会校验字节长度，`msgLen` 须在 1 至 155 字节之间。使用多字节字符时需同时满足两项限制。
