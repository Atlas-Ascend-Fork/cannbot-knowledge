---
type: API
title: aclmdlRICaptureEnd
description: "在发起捕获的 Stream 上结束捕获。是否必须接收模型运行实例取决于开始捕获的接口。"
tags:
- task.lookup
- topic.graph_execution
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/15_model_running_instance_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/model_ri.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_standard_soc.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v100/api_impl_aclgraph.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_session.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
- a3
- a2
- '310p'
---
# aclmdlRICaptureEnd

## 功能说明

结束 Stream 捕获，按捕获方式接收模型运行实例。

## 函数原型

```c
aclError aclmdlRICaptureEnd(aclrtStream stream, aclmdlRI *modelRI)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输入 | 发起捕获时使用的同一非默认 Stream。 |
| modelRI | 输出 | 使用 `aclmdlRICaptureBegin` 开始捕获时，必须传入非空指针接收模型运行实例。使用 `aclmdlRICaptureToModelRIBegin` 时已指定模型运行实例，这里可传 `nullptr`。 |

## 返回值说明

返回 0 表示成功，其他值表示失败，请参见 aclError。

## 约束说明

若 [aclmdlRICaptureBegin](aclmdl_ri_capture_begin.md) 的 mode 非 `ACL_MODEL_RI_CAPTURE_MODE_RELAXED`，须在发起捕获的同一线程结束捕获。

## 最小调用示例

- [`2_advanced_features/model_ri/0_simple_model/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/model_ri/0_simple_model/main.cpp#L96)
- [`2_advanced_features/model_ri/1_model_update/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/model_ri/1_model_update/main.cpp#L101)
- [`2_advanced_features/model_ri/3_cond_model/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/2_advanced_features/model_ri/3_cond_model/main.cpp#L89)
