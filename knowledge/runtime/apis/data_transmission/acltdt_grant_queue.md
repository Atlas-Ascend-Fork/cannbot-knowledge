---
type: API
title: acltdtGrantQueue
description: "向其他进程授予队列管理、入队或出队权限，可组合权限位。当前 API 文档所列产品均不支持本接口。"
tags:
- task.lookup
- topic.implementation.cross_process
- topic.implementation.api_layer.c_api
status: draft
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/17-02_shared_queue_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_tdt_queue.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/queue.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/queue_process.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/acl_tdt_queue/queue_process_sp.cpp
  role: implementation
source_headers:
- include/external/acl/acl_tdt_queue.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T07:44:03Z'
platforms: []
---

# acltdtGrantQueue

## 功能说明

给其他进程授予队列权限。

## 函数原型

```c
aclError acltdtGrantQueue(uint32_t qid, int32_t pid, uint32_t permission, int32_t timeout)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| qid | 输入 | 队列 ID。 |
| pid | 输入 | 被授权进程 ID。 |
| permission | 输入 | 可按位或组合管理（`ACL_TDT_QUEUE_PERMISSION_MANAGE`）、出队（`ACL_TDT_QUEUE_PERMISSION_DEQUEUE`）和入队（`ACL_TDT_QUEUE_PERMISSION_ENQUEUE`）权限。 |
| timeout | 输入 | `-1` 表示阻塞等待，`0` 表示非阻塞，正值为超时时间（毫秒）。实际行为见约束说明。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

该版本文档列出的产品均不支持本接口。

基础处理器返回 `ACL_ERROR_FEATURE_UNSUPPORTED`。SP 分支仅在日志中记录 `timeout`，调用 `rtMemQueueGrant` 时未传入该参数，不能依靠它控制等待时间。
