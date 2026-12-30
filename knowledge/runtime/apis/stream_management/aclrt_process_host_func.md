---
type: API
title: aclrtProcessHostFunc
description: "在用户创建并经 SubscribeHostFunc 注册的线程中等待、处理 Host 回调；timeout 以毫秒计，-1 为无限等待。"
tags:
- task.lookup
- topic.implementation.callback
- topic.implementation.api_layer.c_api
status: draft
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/24_other_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_c/runtime/host_func.c
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime_compact/feature/src/host_func.c
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:39:13Z"
platforms: []
---

# aclrtProcessHostFunc

## 功能说明

本接口仅支持 IPV350。

等待指定时间后触发回调处理，由 [aclrtSubscribeHostFunc](aclrt_subscribe_host_func.md) 指定的线程处理回调。线程由用户自行创建，在线程函数内调用本接口。

## 函数原型

```c
aclError aclrtProcessHostFunc(int32_t timeout)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| timeout | 输入 | 超时时间(ms)，-1 无限等待，>0 等待指定时间 |

## 返回值说明

返回 0 表示成功，其他值表示失败。