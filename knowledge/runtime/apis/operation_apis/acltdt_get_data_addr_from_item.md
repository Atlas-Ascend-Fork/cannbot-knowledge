---
type: API
title: acltdtGetDataAddrFromItem
description: "读取单个 Tensor 数据项的数据地址。接收成功后可直接查询 Dataset 中的数据项。"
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

# acltdtGetDataAddrFromItem

## 功能说明

读取单个 Tensor 数据项的数据地址。

## 函数原型

```c
void *acltdtGetDataAddrFromItem(const acltdtDataItem *dataItem)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | :---: | --- |
| dataItem | 输入 | 待查询的数据项。手工组装时可调用 [acltdtCreateDataItem](acltdt_create_data_item.md) 创建。接收成功后，直接用 [acltdtGetDataItem](acltdt_get_data_item.md) 从 Dataset 中取项。 |

## 返回值说明

返回数据项中的数据地址。`dataItem` 为空指针时返回 `nullptr`。

## 约束说明

接收项的数据由 Dataset 管理。再次接收或销毁 Dataset 前应完成读取，需要保留时先复制数据。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`2_advanced_features/tdt_channel/0_simple_channel/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/tdt_channel/0_simple_channel/main.cpp#L39)
