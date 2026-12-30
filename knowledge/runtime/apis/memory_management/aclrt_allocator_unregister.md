---
type: API
title: aclrtAllocatorUnregister
description: "按 Stream 取消自定义 Allocator 注册，须在销毁 Allocator 前调用。重复注销同一个非空 Stream 不报错。"
tags:
- task.lookup
- topic.implementation.memory_management
- topic.implementation.callback
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-08_custom_memory_allocator.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt_allocator.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/allocator.cpp
  role: implementation
source_headers:
- include/external/acl/acl_rt_allocator.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:39:40Z'
platforms:
- '950'
- a3
- a2
- '310p'
- '910'
---
# aclrtAllocatorUnregister

## 功能说明

取消注册用户自定义 Allocator。

## 函数原型

```c
aclError aclrtAllocatorUnregister(aclrtStream stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输入 | 已注册 Allocator 的 Stream，不能为 NULL。 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 需在销毁 Allocator 前调用。
- 传入非空 Stream 时，未注册或重复注销均返回成功。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`3_memory_advanced/allocator/0_custom_allocator/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/3_memory_advanced/allocator/0_custom_allocator/main.cpp#L127)
