---
type: API
title: acltdtGetSliceInfoFromItem
description: "从接收到的 Dataset 中读取 Tensor 分片数量和分片索引，用于拼接分片。"
tags:
- task.lookup
- topic.implementation.resource_query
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
# acltdtGetSliceInfoFromItem

## 功能说明

获取 Tensor 数据项中的分片数量和分片索引。接收分片数据时，从接收成功的 Dataset 中调用 [acltdtGetDataItem](../operation_apis/acltdt_get_data_item.md) 取出数据项，再查询分片信息。

## 函数原型

```c
aclError acltdtGetSliceInfoFromItem(const acltdtDataItem *dataItem, size_t *sliceNum, size_t* sliceId)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| dataItem | 输入 | 有效的 Tensor 数据项指针。 |
| sliceNum | 输出 | 分片数量。 |
| sliceId | 输出 | 分片索引。 |

## 返回值说明

返回 0 表示成功。任一参数为空指针时返回 `ACL_ERROR_INVALID_PARAM`。

## 约束说明

手工调用 [acltdtCreateDataItem](../operation_apis/acltdt_create_data_item.md) 创建的数据项，其分片数量和索引初始均为 0。接收端应读取收到的分片项，无需重新创建。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`2_advanced_features/tdt_channel/1_channel_capacity/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/tdt_channel/1_channel_capacity/main.cpp#L69)
