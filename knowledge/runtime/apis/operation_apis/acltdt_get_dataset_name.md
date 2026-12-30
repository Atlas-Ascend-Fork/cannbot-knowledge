---
type: API
title: acltdtGetDatasetName
description: "获取 Dataset 的名称字符串。返回指针指向 Dataset 内部存储，名称可能为空字符串。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/en/api_ref/25-03_Operation_APIs.md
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

# acltdtGetDatasetName

## 功能说明

获取 Dataset 的名称。

## 函数原型

```c
const char *acltdtGetDatasetName(const acltdtDataset *dataset)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | :---: | --- |
| dataset | 输入 | 通过 [acltdtCreateDataset](acltdt_create_dataset.md) 创建的 Dataset。 |

## 返回值说明

返回指向 Dataset 内部名称字符串的 `const char *`，名称可能为空字符串。`dataset` 为空指针时返回 `nullptr`。

## 约束说明

不要单独释放返回的指针。若需在名称变化或 Dataset 销毁后使用该名称，应提前复制字符串。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`2_advanced_features/tdt_channel/1_channel_capacity/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/tdt_channel/1_channel_capacity/main.cpp#L74)
