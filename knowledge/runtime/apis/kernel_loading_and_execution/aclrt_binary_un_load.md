---
type: API
title: aclrtBinaryUnLoad
description: 删除 binHandle 指向的算子二进制数据及Device上的拷贝。需在加载时的同一Context下调用。
tags:
- task.lookup
- topic.implementation.kernel_launch
- topic.implementation.resource_lifecycle
- topic.implementation.api_layer.c_api
status: stable
sources:
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/14_Kernel_loading_and_execution.md
    role: primary
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
    role: header
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/kernel.cpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
    role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtBinaryUnLoad

## 功能说明

删除 binHandle 指向的算子二进制数据及Device上的拷贝。需在加载时的同一Context下调用。

- 委托 `rtBinaryUnLoad(binHandle)` 到 RTS 层。

## 函数原型

```c
aclError aclrtBinaryUnLoad(aclrtBinHandle binHandle)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| binHandle | 输入 | 由 `aclrtBinaryLoadFromFile`、`aclrtBinaryLoadFromData` 或 `aclrtBinaryLoad` 返回的非空句柄。 |

## 返回值说明

返回0表示成功，其他值表示失败。

## 约束说明

在与加载时相同的 Context 中，待算子相关任务全部执行完毕后再卸载。频繁加载和卸载可能导致同一进程内 PC 虚拟地址复用并命中缓存，引发算子执行异常或精度问题。

## 最小调用示例

- [`2_advanced_features/kernel/0_launch_kernel/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/kernel/0_launch_kernel/main.cpp#L181)
- [`2_advanced_features/kernel/2_binary_enumerate_functions/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/kernel/2_binary_enumerate_functions/main.cpp#L86)
- [`2_advanced_features/kernel/3_binary_get_function_count/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/kernel/3_binary_get_function_count/main.cpp#L232)
