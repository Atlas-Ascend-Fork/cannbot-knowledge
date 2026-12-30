---
type: API
title: aclrtMemcpy2d
description: "按源、目的行间距 pitch 同步复制二维矩阵，仅支持 Host 与 Device 之间的双向复制（H2D、D2H）。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/common/internal_error_define.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/cc_manager/cc_manager.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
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

在 Host 与 Device 之间按行同步复制二维矩阵。

## 函数原型

```c
aclError aclrtMemcpy2d(void *dst, size_t dpitch, const void *src, size_t spitch, size_t width, size_t height, aclrtMemcpyKind kind)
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

## 最小调用示例

示例分别指定 Host 和 Device 的行间距，执行 H2D 和 D2H 复制。

- [`6_scenarios/image_processing/1_pitched_image_shift/pitched_image_shift.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/6_scenarios/image_processing/1_pitched_image_shift/pitched_image_shift.cpp#L120)
