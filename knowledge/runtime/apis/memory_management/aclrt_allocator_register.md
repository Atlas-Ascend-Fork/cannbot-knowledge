---
type: API
title: aclrtAllocatorRegister
description: "将自定义 Allocator 及回调绑定到 Stream，仅用于单算子模型执行和动态 shape 推理；不同流共用同一 Allocator 时不能并发。"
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
# aclrtAllocatorRegister

## 功能说明

注册用户自定义 Allocator 及回调函数到指定 Stream。

## 函数原型

```c
aclError aclrtAllocatorRegister(aclrtStream stream, aclrtAllocatorDesc allocatorDesc)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输入 | 需注册的 Stream，不能为 NULL |
| allocatorDesc | 输入 | Allocator 描述符，不能为 NULL。须设置 Allocator 对象及分配、释放和获取内存地址的回调函数。 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 仅用于单算子模型执行和动态 shape 模型推理。在算子执行接口或 `aclmdlExecuteAsync` 之前注册。
- 同一 Stream 多次注册时，以最后一次为准。多个 Stream 共用同一 Allocator 时不能并发执行。
- 将内存归还操作系统前，须先同步使用该内存的 Stream。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`3_memory_advanced/allocator/0_custom_allocator/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/3_memory_advanced/allocator/0_custom_allocator/main.cpp#L100)
