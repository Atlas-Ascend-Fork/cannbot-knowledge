---
type: API
title: aclrtCreateStreamWithConfig
description: "按优先级和 flag 创建 Stream。310P 不建议指定 ACL_STREAM_HUGE，Hisilicon5162A 可用该标志增大提交队列深度。"
tags:
- task.lookup
- topic.implementation.resource_lifecycle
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/config/dc/dev_info_reg.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/config/arch5162/dev_info_reg.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_res.cc
  role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T07:44:03Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtCreateStreamWithConfig

## 功能说明

创建带优先级和 flag 的 Stream。相比 [aclrtCreateStream](aclrt_create_stream.md)，本接口可在创建时预申请内部资源（`ACL_STREAM_FAST_LAUNCH`）或启用快速同步（`ACL_STREAM_FAST_SYNC`）。

ACL 将优先级和映射后的标志传给 `rtsStreamCreate`。`ACL_STREAM_FAST_LAUNCH`、`ACL_STREAM_FAST_SYNC`、`ACL_STREAM_PERSISTENT`、`ACL_STREAM_HUGE` 和 `ACL_STREAM_CPU_SCHEDULE` 分别映射到同名的 `RT_STREAM_*` 标志，`ACL_STREAM_DEVICE_USE_ONLY` 映射为 `RT_STREAM_CP_PROCESS_USE`。

## 函数原型

```c
aclError aclrtCreateStreamWithConfig(aclrtStream *stream, uint32_t priority, uint32_t flag)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输出 | 接收 Stream 句柄的指针，不能为空。 |
| priority | 输入 | 优先级，取值为 0～7，数字越小优先级越高。 |
| flag | 输入 | Stream 标志。可指定单个宏，也可将支持组合的宏按位或。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 950、A3、A2、910、310B 上，当前版本设置 `ACL_STREAM_HUGE` 不生效。
- 310P 不建议指定 `ACL_STREAM_HUGE`。缺少大队列深度支持时，创建 Stream 可能返回不支持，不能假定该标志会被忽略。
- Hisilicon5162A 的普通 Stream 提交队列（SQ）深度为 128，指定 `ACL_STREAM_HUGE` 时为 2048。该产品不支持 `ACL_STREAM_FAST_LAUNCH`、`ACL_STREAM_CPU_SCHEDULE` 和 `ACL_STREAM_DEVICE_USE_ONLY`。
- `ACL_STREAM_DEVICE_USE_ONLY` 仅 950、A3、A2、310P 支持，须单独使用。
- IPV350 不支持。

## 最小调用示例

- [`1_basic_features/stream/1_stream_with_failure_mode/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/stream/1_stream_with_failure_mode/main.cpp#L83)
- [`1_basic_features/stream/3_stream_config_query/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/stream/3_stream_config_query/main.cpp#L95)
- [`2_advanced_features/label/0_simple_label/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/label/0_simple_label/main.cpp#L66)
