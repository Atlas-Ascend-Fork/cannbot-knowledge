---
type: API
title: acldumpSaveExceptionInfo
description: 将自定义异常算子 Tensor 数据保存到异常 Dump 路径下，用于 AI Core Error 分析。
tags:
- task.lookup
- task.debugging
- topic.implementation.debugging
- topic.implementation.error_handling
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/18_dump_configuration.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_dump.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/adump/adump/manage/adump_api_platform.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/adump/adump/common/adump_cc_mode.h
  role: implementation
source_headers:
- include/external/acl/acl_dump.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:39:13Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# acldumpSaveExceptionInfo

## 功能说明

将自定义异常算子 Tensor 数据保存到异常算子 Dump 路径下。文件路径格式为 `<dumpPath>/extra-info/data-dump/<deviceId>/<fileName>.custom.{timestamp}`。

## 函数原型

```c
aclError acldumpSaveExceptionInfo(const char *fileName, const char *userTag, const acldumpTensorInfo *tensors, size_t tensorCount)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| fileName | 输入 | 非空文件名，可使用相对路径，不能包含 `..` 路径段。 |
| userTag | 输入 | 自定义维测信息，可选 |
| tensors | 输入 | 非空 Tensor 数组。每项的 `type` 仅支持 `ACL_DUMP_TENSOR_INPUT`、`ACL_DUMP_TENSOR_OUTPUT`、`ACL_DUMP_TENSOR_WORKSPACE`，`shapeNum` 和 `originShapeNum` 均不得超过 25。 |
| tensorCount | 输入 | Tensor 数组的实际元素个数，必须大于 0。 |

## 返回值说明

返回 ACL_SUCCESS 表示成功，其他值表示失败。

## 约束说明

- 需在开启异常算子 Dump 后调用。
- 每个 Tensor 的 `tensorAddr` 必须为非空的 Device 原始地址，`addrType` 为 `ACL_DUMP_ADDR_RAW`，`placement` 为 `ACL_DUMP_PLACEMENT_DEVICE`，`tensorSize` 大于 0。
- 当检测到当前 Device 的机密计算模式为 `HAL_CC_MODE_NORMAL` 时，接口直接返回 `ACL_SUCCESS`，不保存数据。

## 最小调用示例

- [`5_performance/adump/3_save_exception_info/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/5_performance/adump/3_save_exception_info/main.cpp#L131)
