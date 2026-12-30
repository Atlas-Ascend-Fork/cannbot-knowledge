---
type: Concept
title: ACL Graph 条件控制流（IF/WHILE/SWITCH）与子模型
description: ACL Graph 条件控制流通过 CondHandle 选择 IF、WHILE、SWITCH 子图。说明分支数量、Device 条件值的初始化、子模型共用 Notify 的范围及父模型结束捕获的条件。
tags:
- task.design
- topic.graph_execution
- topic.implementation.resource_lifecycle
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/design/features/aclgraph.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/15_model_running_instance_management.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-04_Structs.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/cond_handle/cond_handle.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/cond_handle.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_session.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model_utils.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v100/api_impl_aclgraph.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/api_error_aclgraph.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/cond_op/aclgraph_cond_task.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/cond_op/aclgraph_cond_task_v100.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/inc/aclgraph_cond_task.h
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/common/errcode_manage.cc
  role: implementation
created_at: '2026-10-17T03:45:23Z'
updated_at: '2026-12-22T08:47:58Z'
platforms: ['950', a3, a2]
---
# ACL Graph 条件控制流（IF/WHILE/SWITCH）与子模型

在捕获图中，`aclmdlRIAddCondTask` 创建承载分支或循环体的条件子图。执行父图时，条件任务根据 Device 侧的条件值选择并调度子图。[条件子图及使用限制](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/15_model_running_instance_management.md#L2382)

`aclmdlRICondHandleCreate`、`aclmdlRICondHandleGetCondPtr`、`aclmdlRIAddCondTask` 和 `aclmdlRICaptureToModelRIBegin` 均为试验特性，后续版本可能变更，不支持应用于生产环境中。

## 条件类型与整体流程

`aclmdlRICondTaskParams.size` 指定分支数量。[条件类型](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h#L445)、[分支数说明](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-04_Structs.md#L167)、[数量校验](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/cond_op/aclgraph_cond_task.cc#L295)

| 类型 | 值 | size（分支数） |
| --- | --- | --- |
| `ACL_MODEL_RI_COND_TYPE_IF` | 0 | 1 或 2 |
| `ACL_MODEL_RI_COND_TYPE_WHILE` | 1 | 1 |
| `ACL_MODEL_RI_COND_TYPE_SWITCH` | 2 | 大于 0 |

1. 在父模型捕获期间调用 `aclmdlRICondHandleCreate` 创建条件句柄。`flag` 为 `ACL_MODEL_RI_COND_HANDLE_ASSIGN_DEFAULT` 时，每次模型执行前按 `defaultLaunchValue` 初始化条件值。`flag` 为 0 时，由用户通过 `aclmdlRICondHandleGetCondPtr` 获取 Device 指针并写入条件值。[句柄参数](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/15_model_running_instance_management.md#L2252)、[创建检查](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v100/api_impl_aclgraph.cc#L387)、[执行前初始化](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/cond_handle.cc#L146)
2. 在捕获中的 Stream 上调用 `aclmdlRIAddCondTask`，`flags` 传 0。句柄必须属于该 Stream 正在捕获的模型，已用于添加条件任务的句柄不能再次使用。v100 不支持在通过 `AddStreamToCaptureModel` 追加的 Stream 上添加条件任务。[追加流](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L1318)、[限制检查](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v100/api_impl_aclgraph.cc#L460)、[参数检查](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/api_error_aclgraph.cc#L248)、[句柄与捕获流校验](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v100/api_impl_aclgraph.cc#L426)
3. 对各条件子图成对调用 `aclmdlRICaptureToModelRIBegin` 和 `aclmdlRICaptureEnd`。结束父图捕获时，`CheckSubModelsIsEndCapture` 要求子模型都处于 `READY`，否则返回 `ACL_ERROR_RT_SUB_ACLGRAPH_IS_CAPTURING`。[子图捕获](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/15_model_running_instance_management.md#L2438)、[状态检查](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L2437)、[结束捕获](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_session.cc#L973)、[错误码映射](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/common/errcode_manage.cc#L171)

## CondHandle 与子模型

- [CondHandle](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/cond_handle/cond_handle.hpp#L24) 继承 `NoCopy`，保存条件值的 Device 地址和子模型列表。`Setup` 分配 8 字节 Device 内存并清零。这次清零和每次执行前写入默认值是两个步骤。[内存分配](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/cond_handle.cc#L94)、[执行准备](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L604)
- `CaptureSession::CreateSubCaptureModels` 按 `size` 创建子模型，调用 `SetSubCaptureModelEnable` 标记并通过 `SetCondHandle` 关联句柄。父模型以 Stream ID 和任务 ID 记录任务与句柄的对应关系。[创建子模型](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_session.cc#L495)、[记录映射](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L2452)
- 同一条件句柄下的所有子模型共用一个 Notify。父模型遍历嵌套的子模型，在 Software SQ 构建与回收过程中统一处理 SQ/CQ。绑定资源时还会刷新条件任务的 FunctionCall 内存。[共享 Notify](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_session.cc#L579)、[子模型遍历](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L492)、[分配](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L2610)、[回收](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L1811)、[条件任务刷新](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L1728)

## 条件任务 SQE 结构

v100 的 IF 和 SWITCH 使用 2 个 SQE，WHILE 使用 3 个。[数量定义](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/inc/aclgraph_cond_task.h#L25)、[构造实现](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_info/cond_op/aclgraph_cond_task_v100.cc#L20)

| SQE | 作用 | 适用类型 |
| --- | --- | --- |
| SQE[0] | CondFirst 判断条件并跳转 | IF、WHILE、SWITCH |
| SQE[1] | NotifyWait 等待子模型完成 | IF、WHILE、SWITCH |
| SQE[2] | JumpBack 跳回循环起点 | WHILE |

## 适用条件与失效边界

条件任务依赖 Software SQ 和 `TS_FEATURE_ACLGRAPH_COND_OP`。条件子图随父图执行，不能单独调用 `aclmdlRIExecute`、`aclmdlRIExecuteAsync` 或 `aclmdlRIUpdate`。[能力检查](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model_utils.cc#L363)、[子图操作限制](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/15_model_running_instance_management.md#L2384)、[更新检查](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/api_error_aclgraph.cc#L210)

## 相关知识

- [ACL Graph 捕获-执行分离模型与整体架构](overview.md)——父子模型与对象总览
- [捕获模式与状态机](capture_modes_and_status.md)——子模型 READY 检查
- [跨流捕获与 Event 同步](cross_stream_and_events.md)——显式添加流与执行流之间的依赖
