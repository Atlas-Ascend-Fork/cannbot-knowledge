---
type: Concept
title: ACL Graph 单流捕获与级联流机制
description: ACL Graph 单流捕获记录任务，SQ 深度不足时用级联流续接。说明级联扩展的容量限制，以及 Software SQ 的 SQ/CQ 绑定、重复执行时的复用和资源回收条件。
tags:
- task.design
- topic.graph_execution
- topic.implementation.kernel_launch
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/design/features/aclgraph.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/15_model_running_instance_management.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_session.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/stream_capture.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v100/capture_adapt_v100.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_submit/v200/task_david.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/context/context.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v100/capture_model_adapt_v100.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v200/capture_model_adapt_v200.cc
  role: implementation
created_at: '2026-10-17T03:45:23Z'
updated_at: '2026-12-22T08:47:58Z'
platforms: ['950', a3, a2, 310p]
---
# ACL Graph 单流捕获与级联流机制

`aclmdlRICaptureBegin` 与 `aclmdlRICaptureEnd` 之间捕获的任务暂存在模型中，在执行模型时运行。单个捕获流的 SQ 深度有限，Runtime 可通过级联流续接任务。[捕获语义](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/15_model_running_instance_management.md#L88)

## Stream 的捕获状态

`Stream` 通过 [GetCaptureStatus()](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.hpp#L804) 读取 `NONE`、`ACTIVE` 或 `INVALIDATED`，通过 [GetCaptureStream()](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.hpp#L813) 取得当前捕获流。`CaptureSession::StreamBeginCapture` 要求状态为 `NONE`，否则返回 `RT_ERROR_STREAM_CAPTURED`。[开始捕获](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_session.cc#L726)

## 捕获期的任务记录

普通任务在 `Stream::AllocTask` 的捕获分支中通过回调进入 `StreamCapture::AllocTask`，在当前捕获流上分配并记录任务。捕获流已退出时，分派逻辑可以回到非捕获路径。[分派与退出处理](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc#L5196)、[捕获回调](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_session.cc#L1134)、[任务分配](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/stream_capture.cc#L295)

## 级联流扩展

`NeedCascadeExpandStream` 判断当前占用和预留量之和是否达到 SQ 深度。v100 按已记录的 SQE 数、固定预留量及设备的 `expandStreamRsvTaskNum` 计算。v200 配有任务资源管理器时，改用资源尾位置加固定预留量。[v100 判断](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v100/capture_adapt_v100.cc#L102)、[v200 判断](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/task/task_submit/v200/task_david.cc#L294)

1. `StreamCapture::AllocCascadeStream` 调用 `CaptureSession::AllocCascadeCaptureStream` 创建持久流，并将其关联到当前模型。[创建与关联](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_session.cc#L233)
2. `CondStreamActive` 将新流接在当前捕获流之后，`UpdateCascadeStreamInfo` 更新父子关系和当前捕获流。后续任务转到新流。[切换捕获流](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/stream_capture.cc#L274)
3. 级联流分配失败、激活失败或任务分配失败时，相关分支会调用 `Terminate` 使捕获失效并返回错误。[失效处理](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/stream_capture.cc#L237)、[级联与分配失败](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/stream_capture.cc#L308)

## Software SQ 动态绑定

开始捕获时，启用 Software SQ 需要设备特性 `RT_FEATURE_MODEL_ACL_GRAPH_SOFTWARE_ENABLE`、TS 能力 `TS_FEATURE_SOFTWARE_SQ_ENABLE` 和驱动动态绑定能力 `FEATURE_TRSDRV_SQ_SUPPORT_DYNAMIC_BIND`。[启用条件](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_session.cc#L749)

- **构建与绑定**。执行前，`BuildSqCq` 在需要分配时统计当前模型及子模型的逻辑 SQ 总数。超过 `RT_DEVICE_SQCQ_RES_MAX_NUM` 会返回 `RT_ERROR_DRV_NO_RESOURCES`。`AllocAllSqCq` 为各模型分配 SQ/CQ 和逻辑 SQ 的 Device 地址。`BindSqCq` 通过 `SqSwitchStreamBatch` 批量切换。v100 先发送 SQE 再绑定，v200 先绑定再发送 SQE。[容量检查](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L1632)、[资源分配](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L2566)、[切换](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L1952)、[v100](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v100/capture_model_adapt_v100.cc#L25)、[v200](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v200/capture_model_adapt_v200.cc#L30)
- **重复执行**。已有 `sqCqArray_` 且 `sqCqNum_` 非零时，`BuildSqCq` 增加 `refCount_` 并复用资源。执行结束后 `CaptureModelExecuteFinish` 递减引用计数，后续执行可继续复用。[复用](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L1655)、[完成处理](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L2117)
- **资源回收**。Context 尝试回收资源时调用模型的 `TryRecycleResource`。模型更新和析构也会进入 `ReleaseSqCqAndNotifyId`。引用计数非零时跳过释放。已绑定且无引用时，先释放子模型资源，再解绑当前模型的 SQ/CQ。正常回收或更新使用 `LAZY`，正常析构使用 `DEFAULT`，发生执行异常时使用 `FAULT`。[回收入口](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/context/context.cc#L1627)、[模型回收](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L1752)、[更新](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L2149)、[析构](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L242)、[释放条件与策略](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L1791)

## 适用条件与失效边界

级联流能扩展一条捕获流可记录的任务数量，仍会消耗流和任务资源。捕获期分配失败与执行前 SQ/CQ 构建失败发生在不同阶段。未启用 Software SQ 时，`BuildSqCq` 跳过上述动态绑定流程。[构建入口](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L1644)

## 相关知识

- [ACL Graph 捕获-执行分离模型与整体架构](overview.md)——三阶段分离与对象总览
- [Stream SQ/CQ 异步执行与任务回收机制](../stream_sqcq_async_mechanism.md)——AllocTask 的捕获/非捕获分派
- [捕获模式与状态机](capture_modes_and_status.md)——captureStatus 的取值与转换
