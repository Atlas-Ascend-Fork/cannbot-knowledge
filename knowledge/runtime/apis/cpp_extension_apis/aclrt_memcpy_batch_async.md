---
type: API
title: aclrtMemcpyBatchAsync
description: "C++ 批量内存复制模板，支持统一或分组设置复制属性，可选用带 failIndex 的重载定位出错项。使用锁页 Host 内存或在 Ascend 950 上启用机密计算（CC）时，需同步 Stream 确认整批完成。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_memory.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_david.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/cc_manager/cc_manager.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt_api.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-29T12:13:38Z"
platforms:
- '950'
- a3
- a2
---

# aclrtMemcpyBatchAsync

## 功能说明

本模板仅适用于 C++ 程序，在指定 Stream 上批量复制内存。可为整批复制设置统一属性，也可按组设置不同属性。

- 常规路径下，Host 内存全部为非锁页内存（如通过 `malloc` 申请的内存）时，接口在复制完成后返回。
- Host 内存全部为锁页内存（如通过 `aclrtMallocHost` 申请的内存）时，调用成功仅表示任务下发成功，需同步 Stream 确认复制完成。
- 同一批次混用锁页和非锁页 Host 内存时，部分复制项可能仍在异步执行，需调用 `aclrtSynchronizeStream` 等同步等待接口确认整批复制完成。
- Ascend 950 启用机密计算（CC）时，即使 Host 内存全部为非锁页内存，也应先调用 `aclrtSynchronizeStream` 等接口确认复制完成，再读取结果、复用或释放相关内存。

## 函数原型

```cpp
template <typename T, typename U>
aclError aclrtMemcpyBatchAsync(T **dsts, size_t *destMaxs, U **srcs, size_t *sizes, size_t numBatches, aclrtMemcpyBatchAttr attr, aclrtStream stream)

template <typename T, typename U>
aclError aclrtMemcpyBatchAsync(T **dsts, size_t *destMaxs, U **srcs, size_t *sizes, size_t numBatches, aclrtMemcpyBatchAttr *attrs, size_t *attrsIndexes, size_t numAttrs, aclrtStream stream)

template <typename T, typename U>
aclError aclrtMemcpyBatchAsync(T **dsts, size_t *destMaxs, U **srcs, size_t *sizes, size_t numBatches, aclrtMemcpyBatchAttr attr, size_t *failIndex, aclrtStream stream)

template <typename T, typename U>
aclError aclrtMemcpyBatchAsync(T **dsts, size_t *destMaxs, U **srcs, size_t *sizes, size_t numBatches, aclrtMemcpyBatchAttr *attrs, size_t *attrsIndexes, size_t numAttrs, size_t *failIndex, aclrtStream stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| dsts | 输入 | 目的内存地址数组。 |
| destMaxs | 输入 | 各目的内存区域的容量，单位为字节。每项须满足 `destMaxs[i] >= sizes[i]`。 |
| srcs | 输入 | 源内存地址数组。 |
| sizes | 输入 | 各项的复制长度，单位为字节。 |
| numBatches | 输入 | 批量复制项数，须大于 0。执行复制时，`dsts`、`destMaxs`、`srcs` 和 `sizes` 均须包含至少 `numBatches` 项。 |
| attr | 输入 | 所有复制项共用的内存复制属性，类型为 `aclrtMemcpyBatchAttr`。 |
| attrs | 输入 | 各组的内存复制属性数组，元素类型为 `aclrtMemcpyBatchAttr`。 |
| attrsIndexes | 输入 | 各组起始下标组成的数组。首项须为 0，各项严格递增且小于 `numBatches`。`attrs[k]` 从 `attrsIndexes[k]` 对应的复制项开始生效，到下一组起点之前结束。最后一组覆盖至下标 `numBatches - 1`。 |
| numAttrs | 输入 | `attrs` 和 `attrsIndexes` 两个数组的长度，须满足 `0 < numAttrs <= numBatches`。 |
| failIndex | 输出 | 带此参数的重载须传入非空指针。用于指示出错的复制项下标，从 0 开始。部分参数校验失败时可能不更新该值，建议调用前将其指向的变量初始化为 `SIZE_MAX`。 |
| stream | 输入 | 指定执行内存复制任务的Stream。类型定义请参见aclrtStream。 |

## 返回值说明

返回0表示成功，返回其他值表示失败，请参见aclError。

## 约束说明

- 不带 `failIndex` 的重载调用 C 接口 [aclrtMemcpyBatchAsyncV2](../memory_management/aclrt_memcpy_batch_async_v2.md)，约束见该接口。
- 带 `failIndex` 的重载调用 C 接口 [aclrtMemcpyBatchAsync](../memory_management/aclrt_memcpy_batch_async.md)，约束见该接口。
