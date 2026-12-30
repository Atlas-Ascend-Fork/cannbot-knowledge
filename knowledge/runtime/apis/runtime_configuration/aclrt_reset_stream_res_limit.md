---
type: API
title: aclrtResetStreamResLimit
description: "重置指定 Stream 的 Device 资源限制。重置后优先采用进程级限制，未设置时采用硬件默认值。"
tags:
- task.lookup
- topic.implementation
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/03_runtime_configuration.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/device.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_rt_config.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_rt_config.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:04:10Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---
# aclrtResetStreamResLimit

## 功能说明

调用 `aclrtSetStreamResLimit` 设置指定 Stream 的 Device 资源限制后，可调用本接口重置指定 Stream 的 Device 资源限制，恢复默认配置，此时可通过 `aclrtGetStreamResLimit` 查询生效的资源限制，优先返回进程级限制，未设置时返回硬件默认值。

内部行为（固定 commit `26da5db6` 源码结论，不构成跨版本承诺）：
- `aclrtResetStreamResLimitImpl`（device.cpp:526）通过 `rtsResetStreamResLimit(static_cast<rtStream_t>(stream))` 恢复指定 Stream 的资源限制为默认值。

## 函数原型

```c
aclError aclrtResetStreamResLimit(aclrtStream stream);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输入 | 指定 Stream。传入 NULL 表示默认 Stream。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。