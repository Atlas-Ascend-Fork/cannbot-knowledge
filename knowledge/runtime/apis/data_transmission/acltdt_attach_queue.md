---
type: API
title: acltdtAttachQueue
description: "被授权进程按队列 ID 确认访问权限。当前 API 文档所列产品均不支持该接口。"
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
updated_at: "2026-12-25T07:09:16Z"
platforms: []
---
# acltdtAttachQueue

## 功能说明

被授权进程确认队列权限。

## 函数原型

```c
aclError acltdtAttachQueue(uint32_t qid, int32_t timeout, uint32_t *permission)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| qid | 输入 | 队列 ID。 |
| timeout | 输入 | 超时时间。 |
| permission | 输出 | 低三位从低到高依次表示管理、出队、入队权限，置 1 表示具备对应权限。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

该版本文档列出的产品均不支持本接口。
