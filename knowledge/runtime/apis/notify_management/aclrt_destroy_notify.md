---
type: API
title: aclrtDestroyNotify
description: 销毁 Notify。IPC Notify 需所有涉及进程都销毁后才真正释放。
tags:
- task.lookup
- topic.implementation.resource_lifecycle
- topic.implementation.cross_process
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/08_notify_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/notify.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/notify/notify.cc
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
# aclrtDestroyNotify

## 功能说明

销毁 Notify。对于 IPC Notify，所有涉及该 Notify 的进程都完成释放操作后，Notify 才真正释放。

内部行为（固定 commit `26da5db6` 源码结论，不构成跨版本承诺）：
- `aclrtDestroyNotifyImpl`（notify.cpp:39）对 notify 做空校验，通过 `rtsNotifyDestroy(static_cast<rtNotify_t>(notify))` 释放。

## 函数原型

```c
aclError aclrtDestroyNotify(aclrtNotify notify);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| notify | 输入 | 待销毁的 Notify。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。常见失败场景如下。

| 内部错误 | 触发点 | 调用方处理 |
| --- | --- | --- |
| `ACL_ERROR_INVALID_PARAM` | notify 为空指针 | 提供有效的 Notify |
| `ACL_GET_ERRCODE_RTS(rtErr)` | Notify 句柄或当前 Context 校验失败 | 检查句柄和当前 Context 是否有效 |

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`1_basic_features/stream/2_multi_stream/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/stream/2_multi_stream/main.cpp#L180)
- [`2_advanced_features/kernel/4_launch_blocking/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/kernel/4_launch_blocking/main.cpp#L224)
- [`2_advanced_features/notify/0_ipc_notify_withpid/proc_a.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/notify/0_ipc_notify_withpid/proc_a.cpp#L94)
