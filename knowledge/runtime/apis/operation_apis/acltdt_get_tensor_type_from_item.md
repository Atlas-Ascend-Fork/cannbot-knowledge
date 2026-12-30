---
type: API
title: acltdtGetTensorTypeFromItem
description: "查询数据项的 Tensor 类型，区分正常数据、序列结束、异常和分片标记。接收成功后可直接查询 Dataset 中的数据项。"
tags:
- task.lookup
- topic.implementation.resource_query
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-03_Operation_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_tdt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_channel/tensor_data_transfer.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-02_Enumerations.md
  role: supporting
source_headers:
- include/external/acl/acl_tdt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T10:29:11Z'
platforms:
- '950'
- a3
- a2
- '910'
---

# acltdtGetTensorTypeFromItem

## 功能说明

查询数据项的 Tensor 类型，区分正常数据、序列结束、异常和分片标记。

## 函数原型

```c
acltdtTensorType acltdtGetTensorTypeFromItem(const acltdtDataItem *dataItem)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | :---: | --- |
| dataItem | 输入 | 待查询的数据项。手工组装时可调用 [acltdtCreateDataItem](acltdt_create_data_item.md) 创建。接收成功后，直接用 [acltdtGetDataItem](acltdt_get_data_item.md) 从 Dataset 中取项。 |

## 返回值说明

返回 `acltdtTensorType`。`dataItem` 为空指针时返回 `ACL_TENSOR_DATA_UNDEFINED`。

- `ACL_TENSOR_DATA_TENSOR` 表示正常 Tensor 数据。
- `ACL_TENSOR_DATA_END_OF_SEQUENCE` 表示序列结束。
- `ACL_TENSOR_DATA_ABNORMAL` 表示异常数据。
- `ACL_TENSOR_DATA_SLICE_TENSOR` 表示 Tensor 分片数据，`ACL_TENSOR_DATA_END_TENSOR` 表示分片场景中的最后一个 Tensor。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`2_advanced_features/tdt_channel/0_simple_channel/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/tdt_channel/0_simple_channel/main.cpp#L42)
- [`2_advanced_features/tdt_channel/1_channel_capacity/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/tdt_channel/1_channel_capacity/main.cpp#L73)
