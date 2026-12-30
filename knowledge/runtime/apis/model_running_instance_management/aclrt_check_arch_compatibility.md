---
type: API
title: aclrtCheckArchCompatibility
description: 根据 AI 处理器版本判断算子指令是否兼容。
tags:
- task.lookup
- topic.implementation.resource_query
- topic.architecture
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/15_model_running_instance_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/device.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:04:10Z'
platforms:
- '950'
- a3
- a2
- '310b'
- '310p'
- '910'
---
# aclrtCheckArchCompatibility

## 功能说明

根据 AI 处理器版本判断算子指令是否兼容。

## 函数原型

```c
aclError aclrtCheckArchCompatibility(const char *socVersion, int32_t *canCompatible)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| socVersion | 输入 | 待与当前设备进行算子指令兼容性比较的 AI 处理器版本。 |
| canCompatible | 输出 | 1 表示兼容，0 表示不兼容。 |

## 返回值说明

返回 0 表示成功，其他值表示失败，请参见 aclError。

## 约束说明

仅用于算子指令兼容性判断。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`0_quickstart/3_cross_version/0_runtime_compatibility/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/3_cross_version/0_runtime_compatibility/main.cpp#L69)
