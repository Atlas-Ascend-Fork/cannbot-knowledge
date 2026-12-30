---
type: API
title: aclInitCallbackRegister
description: 注册初始化回调函数。在 aclInit 之前调用则在初始化时触发，在 aclInit 之后调用则立即触发。
tags:
- task.lookup
- topic.implementation.callback
- topic.implementation.resource_lifecycle
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/02_initialization_and_deinitialization.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/callback_api.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/init_callback_manager.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/acl.cpp
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:39:40Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---
# aclInitCallbackRegister

## 功能说明

注册初始化回调函数。在 [aclInit](acl_init.md) 前注册时，初始化过程中按注册类型触发回调。初始化完成后注册时，立即调用回调，忽略该次回调的返回值。

## 函数原型

```c
aclError aclInitCallbackRegister(aclRegisterCallbackType type, aclInitCallbackFunc cbFunc, void *userData);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| type | 输入 | 注册类型，参见 aclRegisterCallbackType。 |
| cbFunc | 输入 | 初始化回调函数。原型：`typedef aclError (*aclInitCallbackFunc)(const char* configStr, size_t len, void *userData)`。 |
| userData | 输入 | 传递给回调函数的用户数据指针。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 回调函数中的 configStr 与 [aclInit](acl_init.md) 的 json 文件内容保持一致。
- `cbFunc` 不能为空。除 `ACL_REG_TYPE_OTHER` 外，同一类型只能有一个有效的回调注册项。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`0_quickstart/5_runtime_lifecycle_callbacks/0_reference_counted_plugin_lifecycle/plugin_lifecycle.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/5_runtime_lifecycle_callbacks/0_reference_counted_plugin_lifecycle/plugin_lifecycle.cpp#L82)
