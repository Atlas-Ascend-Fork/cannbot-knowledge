---
type: API
title: aclrtMemcpy
description: "同步复制 Host 或 Device 内存。按实际复制场景传入有效的 kind，跨 Device 复制按产品要求检查并启用 P2P。"
tags:
- task.lookup
- topic.data_movement.data_copy
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-03_memory_copy_and_set.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_c/runtime/memory.c
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_mem.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T07:44:03Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclrtMemcpy

## 功能说明

在 Host 或 Device 内存之间同步复制数据。`count` 为 0 时直接返回成功，不执行复制。

`count` 非零时，`aclrtMemcpyImpl` 会检查并转换 `kind`，再将转换结果传给 `rtMemcpy`。部分驱动路径会根据复制类型选择复制方式。

## 函数原型

```c
aclError aclrtMemcpy(void *dst, size_t destMax, const void *src, size_t count, aclrtMemcpyKind kind)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| dst | 输入 | 目的内存地址，`count` 非零时不能为空。 |
| destMax | 输入 | 目的内存最大长度，单位为字节。 |
| src | 输入 | 源内存地址，`count` 非零时不能为空。 |
| count | 输入 | 要复制的字节数，不能超过 `destMax`。 |
| kind | 输入 | 按实际复制场景传入有效的 `aclrtMemcpyKind` 枚举值。 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 接口同步执行复制，内部不会隐式执行 Device 同步或流同步。
- 在 Ascend 950PR/950DT、Atlas A2、Atlas 推理系列和 Atlas 训练系列上跨 Device 复制时，先调用 `aclrtDeviceCanAccessPeer` 查询两个 Device 是否支持 P2P，确认支持后调用 `aclrtDeviceEnablePeerAccess` 开启 P2P，再执行复制。

## 最小调用示例

- [`0_quickstart/0_hello_cann/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/0_hello_cann/main.cpp#L49)
- [`0_quickstart/4_custom_kernel_launch/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/4_custom_kernel_launch/main.cpp#L57)
- [`1_basic_features/device/0_device_normal/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/device/0_device_normal/main.cpp#L46)
