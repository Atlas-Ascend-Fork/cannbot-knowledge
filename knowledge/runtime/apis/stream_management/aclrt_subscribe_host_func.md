---
type: API
title: aclrtSubscribeHostFunc
description: "为 IPV350 的 CPU 算子调度注册用户创建的回调线程。每条 Stream 只能注册一个线程，同一线程可服务同一 Device 内的多个 Stream。"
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime_compact/feature/src/subscribe_manager_linux.c
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime_compact/feature/src/stream.c
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms: []
---

# aclrtSubscribeHostFunc

## 功能说明

注册处理 Stream 上回调函数的线程（由用户自行创建）。仅 IPV350 支持。模型含 CPU 算子且通过 `aclmdlExecuteV2` 或 `aclmdlExecuteAsyncV2` 推理时，需配合 `aclrtProcessHostFunc` 和 `aclrtUnSubscribeHostFunc` 完成 CPU 算子调度。

## 函数原型

```c
aclError aclrtSubscribeHostFunc(uint64_t hostFuncThreadId, aclrtStream exeStream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| hostFuncThreadId | 输入 | 指定线程 ID |
| exeStream | 输入 | 指定 Stream（不支持 NULL） |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 可多次调用本接口，将同一个线程注册到同一 Device 内的多个 Stream。
- 不支持给同一 Stream 注册多个线程。