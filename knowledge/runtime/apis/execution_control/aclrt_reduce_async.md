---
type: API
title: aclrtReduceAsync
description: "在指定 Stream 上异步执行归约。310P、910 仅支持 SUM，源内存、目标内存和 Stream 必须位于同一 Device。"
tags:
- task.lookup
- topic.compute.reduction
- topic.implementation.api_layer.c_api
status: stable
sources:
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/12_execution_control.md
    role: primary
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
    role: header
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_standard_soc.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-02_Enumerations.md
    role: supporting
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/config/dc/dev_info_reg.cc
    role: implementation
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/config/cloud/dev_info_reg.cc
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

# aclrtReduceAsync

## 功能说明

异步执行归约操作，支持的操作类型和数据类型因产品而异。

- 校验 `dst`、`src` 非空及 `reserve` 为空。将 `aclDataType` 映射为 `rtDataType`，构造 `rtReduceInfo_t` 后调用 `rtsLaunchReduceAsyncTask`。

## 函数原型

```c
aclError aclrtReduceAsync(void *dst, const void *src, uint64_t count, aclrtReduceKind kind, aclDataType type, aclrtStream stream, void *reserve)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| dst | 输入 | 目的内存地址指针。 |
| src | 输入 | 源内存地址指针。 |
| count | 输入 | 源内存大小，单位为字节，必须大于 0。 |
| kind | 输入 | 操作类型：aclrtReduceKind。 |
| type | 输入 | 数据类型：aclDataType。 |
| stream | 输入 | 指定执行Reduce操作的Stream。 |
| reserve | 输入 | 预留参数，当前固定传NULL。 |

## 返回值说明

返回0表示成功，其他值表示失败。

## 约束说明

- `dst`、`src` 和 `stream` 必须位于同一 Device。
- Atlas 推理系列产品（310P）和 Atlas 训练系列产品（910）仅支持 SUM 操作。

| 产品 | 支持的数据类型 |
| --- | --- |
| Ascend 950 系列 | int8、int16、int32、uint32、fp16、fp32、bf16 |
| Atlas A3、Atlas A2 系列 | int8、int16、int32、fp16、fp32、bf16 |
| Atlas 200I/500 A2 推理产品（310B） | int8、int16、int32、fp16、fp32 |
| Atlas 推理系列（310P） | fp32、fp16、int16 |
| Atlas 训练系列（910） | fp32 |

## 最小调用示例

- [`2_advanced_features/built_in_task/0_reduce_task/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/built_in_task/0_reduce_task/main.cpp#L47)
