---
type: API
title: acltdtSetBufUserData
description: "按偏移写入共享 Buffer 的私有数据区，offset+size 不能超过 96 字节，与主数据区写入区分。"
tags:
- task.lookup
- topic.data_movement.memory_access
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
# acltdtSetBufUserData

## 功能说明

设置共享 Buffer 私有数据。

## 函数原型

```c
aclError acltdtSetBufUserData(acltdtBuf buf, const void *dataPtr, size_t size, size_t offset)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| buf | 输出 | 共享 Buffer。 |
| dataPtr | 输入 | 用户数据地址。 |
| size | 输入 | 数据长度（Byte），≤ 96。 |
| offset | 输入 | 偏移（Byte），≤ 96。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 仅支持在 Atlas 200I/500 A2 推理产品（310B）的 Device 侧使用。
- `buf` 须为已申请的非空 Buffer，`dataPtr` 不能为空。`offset + size` 不得超过 96 字节，也不得超过实际私有数据区大小。
