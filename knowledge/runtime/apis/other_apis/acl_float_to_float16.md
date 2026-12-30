---
type: API
title: aclFloatToFloat16
description: "将 float32 转换为 aclFloat16。NaN 和无穷大按符号位转换为 65504 或 −65504。"
tags:
- task.lookup
- topic.compute.elementwise.type_conversion
- topic.precision
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/24_other_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_base_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/types/fp16.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/types/fp16_impl.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/types/fp16_impl.h
  role: supporting
source_headers:
- include/external/acl/acl_base_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T10:29:11Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclFloatToFloat16

## 功能说明

将 float32 转换为 `aclFloat16`。NaN 和无穷大的转换结果取决于符号位，不随 Device 浮点溢出模式变化。

- 符号位为 0 时饱和到 65504（`0x7BFF`）。
- 符号位为 1 时饱和到 −65504（`0xFBFF`）。

## 函数原型

```c
aclFloat16 aclFloatToFloat16(float value)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| value | 输入 | float32 数据 |

## 返回值说明

转换后的 aclFloat16 数据（实际为 uint16_t 存储）。

## 最小调用示例

以下示例来自 Runtime 固定 commit `26da5db6598567508909715ff2d07bfc37c27e94` 的 `example/`，可作为最小调用入口：

- [`0_quickstart/2_system_info/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/2_system_info/main.cpp#L56)
- [`2_advanced_features/kernel/2_binary_enumerate_functions/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/kernel/2_binary_enumerate_functions/main.cpp#L54)
- [`2_advanced_features/kernel/6_memory_loaded_vector_add/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/kernel/6_memory_loaded_vector_add/main.cpp#L68)
