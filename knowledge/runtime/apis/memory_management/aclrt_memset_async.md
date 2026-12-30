---
type: API
title: aclrtMemsetAsync
description: "将内存填充为指定值。Device 内存按异步任务处理，普通非 UVM Host 内存同步填充，不排入 Stream。"
tags:
- task.lookup
- topic.data_movement.memory_access
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-03_memory_copy_and_set.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_david.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/launch/memory_common.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/memory/memory_task_v200_base.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:23:35Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclrtMemsetAsync

## 功能说明

将指定范围的内存填充为指定值。对 Device 内存，填充任务异步下发到指定 Stream。对普通非 UVM Host 内存，在调用线程中同步填充，不排入 Stream。

## 函数原型

```c
aclError aclrtMemsetAsync(void *devPtr, size_t maxCount, int32_t value, size_t count, aclrtStream stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| devPtr | 输入 | 内存起始地址指针 |
| maxCount | 输入 | 内存最大长度，单位 Byte |
| value | 输入 | 设置的值 |
| count | 输入 | 需设置为指定值的内存长度，单位 Byte |
| stream | 输入 | 指定异步填充任务使用的 Stream。 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- Host 内存须通过 ACL 接口（如 [aclrtMallocHost](aclrt_malloc_host.md)）申请，否则行为未定义。
- 填充普通非 UVM Host 内存时，不能依赖 Stream 保证执行顺序。若此前下发的任务也访问这段内存，应在填充前先同步相应 Stream。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`2_advanced_features/model_ri/5_reusable_buffer_reset/reusable_buffer_reset.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/model_ri/5_reusable_buffer_reset/reusable_buffer_reset.cpp#L62)
