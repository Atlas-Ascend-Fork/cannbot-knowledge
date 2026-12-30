---
type: API
title: aclrtCmoWaitBarrier
description: "在已绑定模型的 Stream 上等待指定 barrierId 的 INVALID Cache 操作完成，与带屏障的 CMO 下发配合。"
tags:
- task.lookup
- topic.data_movement.memory_access
- topic.implementation.synchronization
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-06_CMO_memory_operation.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/kernel.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_memory.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/launch/cmo_barrier_common.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-04_Structs.md
  role: supporting
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '310b'
---
# aclrtCmoWaitBarrier

## 功能说明

在 Stream 上异步下发等待任务，等待指定 `barrierId` 的 Invalid 内存操作执行完成。

## 函数原型

```c
aclError aclrtCmoWaitBarrier(aclrtBarrierTaskInfo *taskInfo, aclrtStream stream, uint32_t flag)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| taskInfo | 输入 | 非空任务信息。`barrierNum` 取 1 至 6，每项 `cmoType` 仅支持 `ACL_RT_CMO_TYPE_INVALID`，`barrierId` 不能为 0。 |
| stream | 输入 | 执行等待任务的 Stream，仅支持通过 `aclmdlRIBindStream` 与模型绑定的 Stream |
| flag | 输入 | 预留，固定配置为 0 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。
