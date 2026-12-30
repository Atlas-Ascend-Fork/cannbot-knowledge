---
type: API
title: acltdtEnqueue
description: "将 acltdtAllocBuf 创建的共享 Buffer 放入队列。当前 API 文档所列产品均不支持本接口。"
tags:
- task.lookup
- topic.data_movement
- topic.implementation.api_layer.c_api
status: draft
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/17-02_shared_queue_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_tdt_queue.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/queue.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/queue_process_host.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/queue_process.cpp
  role: implementation
source_headers:
- include/external/acl/acl_tdt_queue.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T07:44:03Z'
platforms: []
---

# acltdtEnqueue

## 功能说明

向队列添加共享 Buffer 数据。

## 函数原型

```c
aclError acltdtEnqueue(uint32_t qid, acltdtBuf buf, int32_t timeout)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| qid | 输入 | 队列 ID。 |
| buf | 输入 | 共享 Buffer。须由 `acltdtAllocBuf` 申请。 |
| timeout | 输入 | `-1` 表示阻塞等待，`0` 表示非阻塞，正值为超时时间（毫秒）。实际行为见约束说明。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

该版本文档列出的产品均不支持本接口。

Host 分支返回 `ACL_ERROR_FEATURE_UNSUPPORTED`。通用分支遇到队列满时，即使 `timeout=0`，也会先调用 `mmSleep(1)`，再判断是否超时。超时退出时返回 `ACL_ERROR_FAILURE`，不能依赖接口立即返回 `ACL_ERROR_RT_QUEUE_FULL`。
