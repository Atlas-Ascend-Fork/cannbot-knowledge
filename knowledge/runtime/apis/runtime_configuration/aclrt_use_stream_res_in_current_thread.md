---
type: API
title: aclrtUseStreamResInCurrentThread
description: 在当前线程中使用指定 Stream 上的 Device 资源限制。多次调用以最后一次为准。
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
# aclrtUseStreamResInCurrentThread

## 功能说明

在当前线程中使用指定 Stream 上的 Device 资源限制。多次调用设置不同 Stream 以最后一次为准。

内部行为（固定 commit `26da5db6` 源码结论，不构成跨版本承诺）：
- `aclrtUseStreamResInCurrentThreadImpl`（device.cpp:536）通过 `rtsUseStreamResInCurrentThread(static_cast<rtStream_t>(stream))` 将 Stream 级限制绑定到当前线程。

## 函数原型

```c
aclError aclrtUseStreamResInCurrentThread(aclrtStream stream);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输入 | 指定 Stream。需先调用 `aclrtSetStreamResLimit` 设置该 Stream 上的资源限制。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。