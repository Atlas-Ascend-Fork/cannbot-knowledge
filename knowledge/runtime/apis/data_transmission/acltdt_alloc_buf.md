---
type: API
title: acltdtAllocBuf
description: "申请共享 Buffer，数据区最大 4 GB，type 传 ACL_TDT_NORMAL_MEM（0）。仅支持 Atlas 200I/500 A2 推理产品的 Ascend RC 形态。"
tags:
- task.lookup
- topic.implementation.memory_management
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/queue_process_ccpu.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/queue_process_sp.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/queue_process.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_mbuf.cc
  role: implementation
source_headers:
- include/external/acl/acl_tdt_queue.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:23:35Z'
platforms:
- '310b'
---

# acltdtAllocBuf

## 功能说明

申请共享 Buffer 内存。

## 函数原型

```c
aclError acltdtAllocBuf(size_t size, uint32_t type, acltdtBuf *buf)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| size | 输入 | 数据区大小，单位 Byte，最大为 4 GB。 |
| type | 输入 | 内存类型，传入 `ACL_TDT_NORMAL_MEM`（0）。 |
| buf | 输出 | 共享 Buffer。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 仅支持 Atlas 200I/500 A2 推理产品的 Ascend RC 形态。
- 使用完毕后，调用 [acltdtFreeBuf](acltdt_free_buf.md) 释放共享 Buffer。
