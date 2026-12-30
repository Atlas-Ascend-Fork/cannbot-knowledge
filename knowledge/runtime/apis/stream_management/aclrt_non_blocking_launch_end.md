---
type: API
title: aclrtNonBlockingLaunchEnd
description: "结束 NonBlockingLaunchBegin 区间；所有嵌套结束且 Stream 为同步模式时，等待已下发任务完成。"
tags:
- task.lookup
- topic.implementation.synchronization
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/06_stream_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/stream.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error_standard_soc.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/launch_blocking/stream_launch_blocking.cc
  role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
- 'a3'
- 'a2'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtNonBlockingLaunchEnd

## 功能说明

与 [aclrtNonBlockingLaunchBegin](aclrt_non_blocking_launch_begin.md) 配合使用，标记指定 Stream 上任务异步执行的结束点。若仍有未结束的 Begin，相关接口继续异步执行，本次 End 不等待。仅当最外层区间结束，且根据 Stream 属性或 `ASCEND_RT_LAUNCH_BLOCKING` 环境变量判定该 Stream 需要同步时，才等待该 Stream 上此前下发的任务执行完成。

- 委托 `rtNonBlockingLaunchEnd(stream, flag)` 到 RTS 层。

## 函数原型

```c
aclError aclrtNonBlockingLaunchEnd(aclrtStream stream, uint64_t flag)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输入 | 指定 Stream。传入 NULL 表示当前 Context 的默认 Stream。 |
| flag | 输入 | 预留参数，固定配置为 0。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 仅 950、A3、A2 支持。
- Stream 不能处于捕获状态，不能是模型流或已绑定模型运行实例的流。
- 不支持 ACL_STREAM_PERSISTENT、ACL_STREAM_CPU_SCHEDULE、ACL_STREAM_DEVICE_USE_ONLY 类型的 Stream。
- Begin 和 End 必须在同一 Stream 上成对调用，建议在同一线程中调用。支持嵌套，每次 Begin 都要对应一次 End。未先调用 Begin 时，End 返回失败。
- 异步区间仅作用于 `aclrtLaunchKernel`、`aclrtLaunchKernelV2`、`aclrtLaunchKernelWithConfig`、`aclrtLaunchKernelWithHostArgs`、`aclrtLaunchKernelWithArgsArray`、`aclrtLaunchSIMTKernelWithArgsArray`、`aclrtLaunchSIMTKernelWithHostArgs` 和 `aclmdlRIExecuteAsync`。

## 最小调用示例

- [`2_advanced_features/kernel/4_launch_blocking/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/kernel/4_launch_blocking/main.cpp#L355)
