---
type: API
title: acltdtGetBufFromChain
description: 获取链表中第 index 个 Buffer。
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
# acltdtGetBufFromChain

## 功能说明

获取链表中第 index 个 Buffer。

## 函数原型

```c
aclError acltdtGetBufFromChain(acltdtBuf headBuf, uint32_t index, acltdtBuf *buf)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| headBuf | 输入 | 共享 Buffer 链的首个 Buffer，须通过 `acltdtAllocBuf` 或 `acltdtCopyBufRef` 获取，不能为空。 |
| index | 输入 | 序号（从 0 开始）。 |
| buf | 输出 | 索引为 `index` 的共享 Buffer，输出指针不能为空。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 仅 Atlas 200I/500 A2 推理产品支持。Host 运行模式下返回 `ACL_ERROR_FEATURE_UNSUPPORTED`。
