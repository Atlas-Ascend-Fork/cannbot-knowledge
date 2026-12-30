---
type: API
title: acltdtGetDataItem
description: "按索引从 Dataset 获取数据项。手工组装时先添加数据项，接收成功后可直接读取。"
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

# acltdtGetDataItem

## 功能说明

获取 Dataset 中指定索引的数据项。

## 函数原型

```c
acltdtDataItem *acltdtGetDataItem(const acltdtDataset *dataset, size_t index)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | :---: | --- |
| dataset | 输入 | 通过 [acltdtCreateDataset](acltdt_create_dataset.md) 创建的 Dataset。 |
| index | 输入 | 从 0 开始的索引，须小于 [acltdtGetDatasetSize](acltdt_get_dataset_size.md) 返回的数据项个数。 |

## 返回值说明

成功时返回数据项指针。`dataset` 为空指针或索引越界时返回 `nullptr`。

## 约束说明

- 手工组装时，先调用 [acltdtAddDataItem](acltdt_add_data_item.md) 添加数据项。
- [acltdtReceiveTensor](../data_transmission/acltdt_receive_tensor.md) 接收成功后可直接取项。接收项由 Dataset 管理，不要再次添加或单独销毁。复用或销毁 Dataset 前应完成读取，需保留的数据应先复制。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`2_advanced_features/tdt_channel/0_simple_channel/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/tdt_channel/0_simple_channel/main.cpp#L27)
- [`2_advanced_features/tdt_channel/1_channel_capacity/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/tdt_channel/1_channel_capacity/main.cpp#L62)
- [`2_advanced_features/tdt_common_utils.h`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/tdt_common_utils.h#L62)
