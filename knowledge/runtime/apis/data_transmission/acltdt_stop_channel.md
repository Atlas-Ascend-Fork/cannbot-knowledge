---
type: API
title: acltdtStopChannel
description: "仅对名称以 TF_RECEIVE_ 开头且后缀非空的 CreateChannel 接收通道请求唤醒。其他 CreateChannel 通道及 WithCapacity 通道直接返回成功，不执行唤醒。"
tags:
- task.lookup
- topic.implementation.synchronization
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/17-01_tensor_data_transfer.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_tdt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_channel/tensor_data_transfer.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_channel/tensor_data_transfer.h
  role: implementation
source_headers:
- include/external/acl/acl_tdt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:39:40Z'
platforms:
- '950'
- a3
- a2
- '910'
aliases:
- 张量通道
- tensor channel
- TDT
---
# acltdtStopChannel

## 功能说明

对于 [acltdtCreateChannel](acltdt_create_channel.md) 创建的接收通道，只有通道名以 `TF_RECEIVE_` 开头且前缀后至少有一个字符时，才会请求唤醒阻塞的线程。

## 函数原型

```c
aclError acltdtStopChannel(acltdtChannelHandle *handle)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| handle | 输入 | 通道。需提前创建。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 需在发送/接收线程之外调用。
- CreateChannel 通道名不带该前缀，或名称恰为 `TF_RECEIVE_` 时，直接返回成功，不执行唤醒。
- 对 [acltdtCreateChannelWithCapacity](acltdt_create_channel_with_capacity.md) 创建的通道，本接口直接返回成功，不执行唤醒。若应用需要协调退出，可在收发时使用正数毫秒超时，让线程在每次调用返回后检查应用的退出信号。
- 返回成功不代表已有线程被唤醒。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`2_advanced_features/tdt_channel/0_simple_channel/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/tdt_channel/0_simple_channel/main.cpp#L109)
- [`2_advanced_features/tdt_channel/1_channel_capacity/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/tdt_channel/1_channel_capacity/main.cpp#L111)
