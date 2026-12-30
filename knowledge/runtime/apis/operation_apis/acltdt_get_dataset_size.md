---
type: API
title: acltdtGetDatasetSize
description: 获取acltdtDataset中acltdtDataItem的个数。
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
source_headers:
- include/external/acl/acl_tdt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:39:40Z'
platforms:
- '950'
- a3
- a2
- '910'
---

# acltdtGetDatasetSize

## 功能说明

获取acltdtDataset中acltdtDataItem的个数。

## 函数原型

```c
size_t acltdtGetDatasetSize(const acltdtDataset *dataset)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | :---: | --- |
| dataset | 输入 | acltdtDataset类型的指针。<br>需提前调用[acltdtCreateDataset](acltdt_create_dataset.md)接口创建acltdtDataset类型的数据。 |

## 返回值说明

acltdtDataItem的个数。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`2_advanced_features/tdt_channel/0_simple_channel/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/tdt_channel/0_simple_channel/main.cpp#L21)
- [`2_advanced_features/tdt_common_utils.h`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/tdt_common_utils.h#L60)
