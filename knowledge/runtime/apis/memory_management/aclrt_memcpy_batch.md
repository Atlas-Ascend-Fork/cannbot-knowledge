---
type: API
title: aclrtMemcpyBatch
description: "批量同步内存复制，批次内无序，仅支持 Host 与 Device 间的单一方向。部分错误不会通过 failIndex 返回失败项下标。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_memory.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/cc_manager/cc_manager.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/config/950/dev_info_proc_func.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/runtime_v200/runtime_adapt.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_memory.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T12:02:25Z'
platforms:
- '950'
- a3
- a2
---

# aclrtMemcpyBatch

## 功能说明

批量同步复制内存。`failIndex` 和 `sizes` 非空、`numBatches` 大于 0 且所有复制项的长度均为 0 时，接口直接返回成功，不下发复制任务。

## 函数原型

```c
aclError aclrtMemcpyBatch(void **dsts, size_t *destMaxs, void **srcs, size_t *sizes, size_t numBatches, aclrtMemcpyBatchAttr *attrs, size_t *attrsIndexes, size_t numAttrs, size_t *failIndex)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| dsts | 输入 | 目的内存地址数组 |
| destMaxs | 输入 | 内存复制最大长度数组 |
| srcs | 输入 | 源内存地址数组 |
| sizes | 输入 | 内存复制长度数组 |
| numBatches | 输入 | 数组长度 |
| attrs | 输入 | 内存复制属性数组，长度为 numAttrs |
| attrsIndexes | 输入 | 各组属性开始适用的复制项下标数组，长度为 numAttrs；具体作用范围见约束说明 |
| numAttrs | 输入 | attrs 和 attrsIndexes 两个数组的长度 |
| failIndex | 输出 | 失败项下标的输出地址，不能为空。建议调用前将 `*failIndex` 初始化为 `SIZE_MAX`。 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- 调用失败时先检查返回码。仅在内存属性或复制方向校验失败且 `*failIndex < numBatches` 时，才用该下标定位复制项。部分错误不会写回下标。
- 批次内的复制操作无序，不保证按数组元素顺序执行。
- 整个批次只能执行 Host→Device 或 Device→Host 中的一种方向，不支持混合方向或 Device→Device。
- `attrs` 和 `attrsIndexes` 的长度均为 `numAttrs`。对 `0 <= k < numAttrs - 1`，`attrs[k]` 作用于复制项 `attrsIndexes[k]` 至 `attrsIndexes[k + 1] - 1`；最后一组作用至 `numBatches - 1`。
- `attrsIndexes[0]` 必须为 `0`，各项严格递增，最后一项小于 `numBatches`，且 `numAttrs <= numBatches`。
- 例如 10 项复制中，前 6 项使用 `attrs[0]`、后 4 项使用 `attrs[1]` 时，应设置 `numAttrs=2`、`attrsIndexes={0,6}`。
