---
type: API
title: acltdtGetBufUserData
description: "按偏移读取共享 Buffer 的私有数据区，offset+size 不能超过 96 字节，与主数据区读取区分。"
tags:
- task.lookup
- topic.implementation.resource_query
- topic.memory
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/17-03_shared_buffer_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_tdt_queue.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/queue.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/acl_tdt_queue_manager.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/queue_process_host.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/queue_process.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
source_headers:
- include/external/acl/acl_tdt_queue.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '310b'
---
# acltdtGetBufUserData

## 功能说明

从共享 Buffer 私有数据区的 `offset` 处复制 `size` 字节到用户提供的内存。

## 函数原型

```c
aclError acltdtGetBufUserData(const acltdtBuf buf, void *dataPtr, size_t size, size_t offset)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| buf | 输入 | 通过 `acltdtAllocBuf` 或 `acltdtCopyBufRef` 获取的非空共享 Buffer。 |
| dataPtr | 输出 | 由用户申请的非空目标内存地址。 |
| size | 输入 | 数据长度（Byte），≤ 96。 |
| offset | 输入 | 偏移（Byte），≤ 96。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 仅 Atlas 200I/500 A2 推理产品支持。Host 运行模式下返回 `ACL_ERROR_FEATURE_UNSUPPORTED`。
- 私有数据区默认大小为 96 字节。`offset + size` 不得超过 96 字节，也不得超过实际私有数据区大小。
