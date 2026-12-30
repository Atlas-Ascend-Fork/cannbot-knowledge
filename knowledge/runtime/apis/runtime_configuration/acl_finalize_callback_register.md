---
type: API
title: aclFinalizeCallbackRegister
description: 注册去初始化回调函数。在 aclFinalize 之前调用，去初始化时触发。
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
# aclFinalizeCallbackRegister

## 功能说明

注册去初始化回调函数。注册后在 `aclFinalizeInternal` 执行时通过 `InitCallbackManager::NotifyFinalizeCallback` 按 type 触发。

内部行为（固定 commit `26da5db6` 源码结论，不构成跨版本承诺）：
- `aclFinalizeInternal` 中依次以 `ACL_REG_TYPE_ACL_OP_COMPILER`、`ACL_REG_TYPE_ACL_MODEL`、`ACL_REG_TYPE_ACL_DVPP`、`ACL_REG_TYPE_OTHER` 调用 `NotifyFinalizeCallback`。
- 回调通过 `InitCallbackManager` 管理，与 Init 回调池独立。

## 函数原型

```c
aclError aclFinalizeCallbackRegister(aclRegisterCallbackType type, aclFinalizeCallbackFunc cbFunc, void *userData);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| type | 输入 | 注册类型，参见 aclRegisterCallbackType。 |
| cbFunc | 输入 | 去初始化回调函数。原型：`typedef aclError (*aclFinalizeCallbackFunc)(void* userData)`。 |
| userData | 输入 | 传递给回调函数的用户数据指针。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- `cbFunc` 不能为空。除 `ACL_REG_TYPE_OTHER` 外，同一类型只能有一个有效的回调注册项。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`0_quickstart/5_runtime_lifecycle_callbacks/0_reference_counted_plugin_lifecycle/plugin_lifecycle.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/5_runtime_lifecycle_callbacks/0_reference_counted_plugin_lifecycle/plugin_lifecycle.cpp#L117)
