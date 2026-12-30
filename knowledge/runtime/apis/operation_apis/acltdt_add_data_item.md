---
type: API
title: acltdtAddDataItem
description: "向已创建的 Dataset 就地追加 DataItem 指针。同一 Dataset 中不能混放 Host 侧和 Device 侧的数据。"
tags:
- task.lookup
- topic.implementation.resource_lifecycle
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
updated_at: '2026-12-25T07:44:03Z'
platforms:
- '950'
- a3
- a2
- '910'
---

# acltdtAddDataItem

## 功能说明

向已有的 `acltdtDataset` 就地追加 `acltdtDataItem` 指针，不返回新的 Dataset 句柄。

## 函数原型

```c
aclError acltdtAddDataItem(acltdtDataset *dataset, acltdtDataItem *dataItem)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | :---: | --- |
| dataset | 输入 | 由 [acltdtCreateDataset](acltdt_create_dataset.md) 创建的非空 `acltdtDataset` 指针。 |
| dataItem | 输入 | 由 [acltdtCreateDataItem](acltdt_create_data_item.md) 创建的非空 `acltdtDataItem` 指针。 |

## 返回值说明

返回 0 表示成功，其他值表示失败，请参见 aclError。

## 约束说明

- 同一 Dataset 中不能混放 Host 侧和 Device 侧的数据。两者的内存类型已确定且不一致时，返回 `ACL_ERROR_INVALID_PARAM`。
- 已有普通数据项的 Dataset 可以继续追加。若 Dataset 中的数据项由内部管理（`freeSelf` 为真），则返回 `ACL_ERROR_FEATURE_UNSUPPORTED`。

## 最小调用示例

- [`2_advanced_features/tdt_common_utils.h`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/tdt_common_utils.h#L46)
