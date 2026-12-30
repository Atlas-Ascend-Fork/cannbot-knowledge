---
type: API
title: aclrtSwitchStream
description: "比较 Device 内存中的条件值，条件成立时异步跳转到目标 Stream。当前流和目标流均须绑定模型，falseStream 必须为 NULL。"
tags:
- task.lookup
- topic.graph_execution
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_david.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/launch/cond_stars.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/launch/cond_starsv2.cc
  role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:39:40Z'
platforms:
- '950'
- 'a2'
- '310b'
- '310p'
- '910'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtSwitchStream

## 功能说明

根据条件在 Stream 之间跳转。异步接口。跳转成功后，只执行所跳转的 Stream 上的任务，当前 Stream 上的任务停止执行。

内部行为 （固定 commit `26da5db6` 源码结论）：

- 委托 `rtsSwitchStream(leftValue, cond, rightValue, dataType, trueStream, falseStream, stream)` 到 RTS 层。ACL 层校验 leftValue、rightValue、trueStream、stream 非 NULL，falseStream 必须为 NULL。

## 函数原型

```c
aclError aclrtSwitchStream(void *leftValue, aclrtCondition cond, void *rightValue, aclrtCompareDataType dataType, aclrtStream trueStream, aclrtStream falseStream, aclrtStream stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| leftValue | 输入 | 左值数据的 Device 内存地址。 |
| cond | 输入 | 比较条件（aclrtCondition）。 |
| rightValue | 输入 | 右值数据的 Device 内存地址。 |
| dataType | 输入 | 比较数据类型（aclrtCompareDataType）。 |
| trueStream | 输入 | 条件成立时执行的目标 Stream，须已绑定模型。 |
| falseStream | 输入 | 预留参数，当前固定传 NULL。 |
| stream | 输入 | 执行跳转任务的当前 Stream，须已绑定模型。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- A3 不支持。
- IPV350 不支持。
- 返回成功表示任务下发成功。仅在条件成立并执行跳转后，当前 Stream 才停止执行。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`2_advanced_features/model_ri/2_model_switch/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/model_ri/2_model_switch/main.cpp#L156)
