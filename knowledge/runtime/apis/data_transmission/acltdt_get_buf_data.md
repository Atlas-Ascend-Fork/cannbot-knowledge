---
type: API
title: acltdtGetBufData
description: "从 AllocBuf 或 CopyBufRef 创建的共享 Buffer 获取 Device 数据区指针及容量字节数。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/queue_process.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/queue_process_host.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_mbuf.cc
  role: implementation
source_headers:
- include/external/acl/acl_tdt_queue.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:39:40Z'
platforms:
- '310b'
---
# acltdtGetBufData

## 功能说明

获取共享 Buffer 数据区指针和长度。

## 函数原型

```c
aclError acltdtGetBufData(const acltdtBuf buf, void **dataPtr, size_t *size)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| buf | 输入 | Buffer。须 AllocBuf 或 CopyBufRef 申请。 |
| dataPtr | 输出 | Device 侧地址。 |
| size | 输出 | 数据区长度（Byte）。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 仅支持在 Atlas 200I/500 A2 推理产品（310B）的 Device 侧使用。
- `size` 返回数据区容量。查询有效数据长度请调用 [acltdtGetBufDataLen](acltdt_get_buf_data_len.md)。
