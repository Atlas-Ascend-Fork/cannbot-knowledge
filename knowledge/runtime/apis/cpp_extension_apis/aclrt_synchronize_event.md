---
type: API
title: aclrtSynchronizeEvent
description: "C++ 带 timeout 的 Event 同步封装，阻塞当前 Host 线程等待捕获任务完成；-1 永久等待，正值以毫秒计。"
tags:
- task.lookup
- topic.implementation.synchronization
- topic.implementation.api_layer.cpp_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/26_cpp_extension_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt_api.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/event.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/event/event.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt_api.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:39:40Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclrtSynchronizeEvent

## 功能说明

阻塞当前线程运行直到Event捕获的所有任务都执行完成。同时，本接口支持用户设置永久等待、或配置具体的超时时间，若配置具体的超时时间，则当应用程序异常时可根据所设置的超时时间自行退出。
本接口仅适用于 C++ 程序，内部调用 C 接口 [aclrtSynchronizeEventWithTimeout](../event_management/aclrt_synchronize_event_with_timeout.md)。

## 函数原型

```cpp
aclError aclrtSynchronizeEvent(aclrtEvent event, int32_t timeout)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| event | 输入 | 需等待的Event。类型定义请参见aclrtEvent。 |
| timeout | 输入 | 超时时间，单位为毫秒。`-1` 表示永久等待，指定时长时须传正整数，不能传 `0`。 |

## 返回值说明

返回0表示成功，返回其他值表示失败，请参见aclError。

## 约束说明

- 不支持同步已关联捕获流、正在捕获或以 `ACL_EVENT_EXTERNAL` 创建的 Event。若最近一次记录所在的 Stream 已绑定模型，还需满足外部 Record 或 Wait 条件，详见 [aclrtSynchronizeEventWithTimeout](../event_management/aclrt_synchronize_event_with_timeout.md)。
