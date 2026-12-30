---
type: API
title: aclmdlRIDebugJsonPrint
description: 维测场景下将模型运行实例信息以 JSON 格式导出到文件。
tags:
- task.lookup
- task.debugging
- topic.graph_execution
- topic.implementation.debugging
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/15_model_running_instance_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/model_ri.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/common/utils.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/model_aclgraph.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:39:40Z'
platforms:
- '950'
- a3
- a2
- '310p'
---
# aclmdlRIDebugJsonPrint

## 功能说明

维测场景下将模型运行实例信息以 JSON 格式导出到文件。

## 函数原型

```c
aclError aclmdlRIDebugJsonPrint(aclmdlRI modelRI, const char *path, uint32_t flags)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| modelRI | 输入 | 有效的模型运行实例。 |
| path | 输入 | 包含文件名的导出路径，所在目录须存在且有读写权限。已有同名文件可能被覆盖。 |
| flags | 输入 | `ACL_MDLRI_DEBUG_JSON_PRINT_SUMMARY` 导出基础信息。`ACL_MDLRI_DEBUG_JSON_PRINT_VERBOSE` 还会导出 AI Core 算子的核函数参数信息。 |

## 返回值说明

返回 0 表示成功，其他值表示失败，请参见 aclError。

## 约束说明

仅维测场景使用。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`2_advanced_features/model_ri/0_simple_model/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/model_ri/0_simple_model/main.cpp#L99)
