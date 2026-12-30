---
type: API
title: aclrtDestroyLabelList
description: 销毁标签列表。
tags:
- task.lookup
- topic.implementation.resource_lifecycle
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/10_label_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/label.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/common/log_inner.h
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_model.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:39:40Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---
# aclrtDestroyLabelList

## 功能说明

销毁标签列表。

内部行为（固定 commit `26da5db6` 源码结论，不构成跨版本承诺）：
- `aclrtDestroyLabelListImpl`（label.cpp:73）对 labelList 做空校验，通过 `rtsLabelSwitchListDestroy(reinterpret_cast<void*>(labelList))` 释放标签列表资源。

## 函数原型

```c
aclError aclrtDestroyLabelList(aclrtLabelList labelList);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| labelList | 输入 | 通过 [aclrtCreateLabelList](aclrt_create_label_list.md) 创建的标签列表。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。常见失败场景如下。

| 内部错误 | 触发点 | 调用方处理 |
| --- | --- | --- |
| `ACL_ERROR_INVALID_PARAM` | labelList 为空指针 | 提供有效的标签列表 |

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`2_advanced_features/label/0_simple_label/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/label/0_simple_label/main.cpp#L133)
