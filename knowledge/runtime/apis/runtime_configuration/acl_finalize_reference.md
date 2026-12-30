---
type: API
title: aclFinalizeReference
description: "与 aclInit 成对使用，逐次释放初始化引用。释放最后一个引用时执行资源清理，可通过 refCount 获取剩余引用计数。"
tags:
- task.lookup
- topic.implementation.resource_lifecycle
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/02_initialization_and_deinitialization.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/acl.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:04:10Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---
# aclFinalizeReference

## 功能说明

与 [aclInit](acl_init.md) 成对使用，每次释放一个初始化引用。释放最后一个引用时执行清理，清理成功后计数归零。[aclFinalize](acl_finalize.md) 一次清理所有引用。

内部行为（固定 commit `26da5db6` 源码结论，不构成跨版本承诺）：
- `aclFinalizeReferenceImpl` 获取递归锁，读取当前计数 `aclInitRefCount`。
- 若 `refCount` 非空，返回前写入调用后的引用计数。
- 若计数大于 1：计数减一并返回成功（未触发真正清理）。
- 若计数小于 1：返回 `ACL_ERROR_REPEAT_FINALIZE`。
- 若计数等于 1，调用 `aclFinalizeInternal()` 清理资源，成功后计数置 0。若清理提前失败，返回对应错误并保留计数 1。

## 函数原型

```c
aclError aclFinalizeReference(uint64_t *refCount);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| refCount | 输入&输出 | 返回调用后的引用计数。不需要获取时可传 nullptr。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。常见失败场景如下。

| 内部错误 | 触发点 | 调用方处理 |
| --- | --- | --- |
| `ACL_ERROR_REPEAT_FINALIZE` | 引用计数已为零（无匹配的 [aclInit](acl_init.md)） | 检查 Init/Finalize 调用配对 |
| `ACL_ERROR_INTERNAL_ERROR` | Dump 服务去初始化回调缺失或执行失败 | 检查 Dump 回调注册和日志 |

## 约束说明

- 必须与 [aclInit](acl_init.md) 成对调用，支持顺序或并发调用，调用次数必须匹配。
- 应用进程退出前必须确保已调用 [aclFinalize](acl_finalize.md) 或本接口完成去初始化。
- 不建议在析构函数中调用。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`0_quickstart/5_runtime_lifecycle_callbacks/0_reference_counted_plugin_lifecycle/plugin_lifecycle.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/5_runtime_lifecycle_callbacks/0_reference_counted_plugin_lifecycle/plugin_lifecycle.cpp#L142)
