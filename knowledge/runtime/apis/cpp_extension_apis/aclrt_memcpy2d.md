---
type: API
title: aclrtMemcpy2d
description: "C++ 模板按行同步复制二维矩阵，源、目的行间距 pitch 和每行宽度 width 均以字节为单位。"
tags:
- task.lookup
- topic.data_movement.data_copy
- topic.implementation.api_layer.cpp_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/26_cpp_extension_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt_api.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-03_memory_copy_and_set.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/common/internal_error_define.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/cc_manager/cc_manager.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt_api.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-22T08:45:51Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclrtMemcpy2d

## 功能说明

C++ 模板将源、目的指针转换后调用同名 [C 接口 aclrtMemcpy2d](../memory_management/aclrt_memcpy2d.md)，按行同步复制二维矩阵。

## 函数原型

```cpp
template <typename T, typename U>
aclError aclrtMemcpy2d(T *dst, size_t dpitch, const U *src, size_t spitch, size_t width, size_t height, aclrtMemcpyKind kind)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| dst | 输入 | 目的内存地址。 |
| dpitch | 输入 | 目的内存中相邻两行起始地址的字节间距。 |
| src | 输入 | 源内存地址。 |
| spitch | 输入 | 源内存中相邻两行起始地址的字节间距。 |
| width | 输入 | 每行复制的字节数，最大为 `min(dpitch, spitch, 5000000)`。 |
| height | 输入 | 复制的行数，不能超过 5242880。 |
| kind | 输入 | 内存复制类型，见 `aclrtMemcpyKind`。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。当 `width` 或 `height` 为 0 时，直接返回成功，不执行复制。

## 约束说明

- 仅支持 Host 到 Device（`ACL_MEMCPY_HOST_TO_DEVICE`）和 Device 到 Host（`ACL_MEMCPY_DEVICE_TO_HOST`）两个方向。
- 使用 `ACL_MEMCPY_DEFAULT` 时，Runtime 根据源、目的内存地址自动判断复制方向。若无法确定为 Host 到 Device 或 Device 到 Host，接口返回失败。
- Atlas 推理系列产品（310P）的 Control CPU 开放形态及该系列加速模块产品不支持本接口。
- Atlas 200I/500 A2 推理产品（310B）的 Ascend RC 形态不支持本接口。
