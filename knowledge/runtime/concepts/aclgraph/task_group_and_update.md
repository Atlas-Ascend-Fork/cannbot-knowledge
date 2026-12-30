---
type: Concept
title: ACL Graph TaskGroup 任务组与模型更新
description: ACL Graph 任务组标记与更新、分界点捕获和模型参数更新。说明同一任务组的并发限制、TaskSetParams 缓存参数的时机，以及 aclmdlRIUpdate 对运行状态的检查。
tags:
- task.design
- topic.graph_execution
- topic.implementation.resource_lifecycle
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/design/features/aclgraph.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/dev_guide/04-03_task_update.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/15_model_running_instance_management.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_session.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/stream_capture.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/model/capture_model.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model_utils.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_standard_soc.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v100/api_impl_aclgraph.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc
  role: implementation
created_at: '2026-10-17T03:45:23Z'
updated_at: '2026-12-22T08:47:58Z'
platforms: ['950', a3, a2]
---
# ACL Graph TaskGroup 任务组与模型更新

动态 Shape 或参数变化时，可按需要更新的任务范围选择分界点捕获或任务组标记。任务组更新与模型级参数更新使用不同的状态和接口。

## 两种更新方式

- **分界点捕获**适合大量任务更新。分别捕获待更新任务前后的任务，分成多个模型执行，需考虑模型数量和资源消耗。
- **任务组标记更新**适合少量单算子任务。更新可与模型中其他任务的执行并发，但同一任务组不支持多线程、多 Stream 并发更新。[任务更新方式与限制](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/dev_guide/04-03_task_update.md#L13)

## TaskGroup 结构

[TaskGroup](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.hpp#L156) 记录任务所在的 Stream、任务 ID、更新标记和更新进度。

```cpp
struct TaskGroup {
    std::vector<std::pair<uint16_t, uint16_t>> taskIds; // streamId + taskId
    bool isUpdate{false};
    uint32_t updateTaskIndex{0};
};
```

1. 捕获期间，用 `aclmdlRICaptureTaskGrpBegin` 和 `aclmdlRICaptureTaskGrpEnd` 标记任务组。`CaptureSession` 将 Stream 的任务组状态从 `NONE` 切到 `SAMPLE`。正常结束后，模型保存任务组，调用方取得句柄。捕获失效或组内出错时，不返回有效句柄。[开始标记](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_session.cc#L310)、[结束标记](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_session.cc#L357)
2. 更新时，调用 `aclmdlRICaptureTaskUpdateBegin(stream, handle)`，按原组的任务数量和类型下发任务，再调用 `aclmdlRICaptureTaskUpdateEnd`。Stream 已在标记或更新、句柄正在更新，或组内任务已禁用或回收时，不能开始更新。[更新前检查](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_session.cc#L415)、[任务匹配要求](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/15_model_running_instance_management.md#L445)
3. 进入 `UPDATE` 状态后，`Stream::AllocTask` 走任务组更新分支，按记录的任务 ID 逐项匹配。结束时校验已匹配数量，未更新完整会报错。异步任务的结束标记返回成功不代表任务已经执行完成。[任务分派](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/stream/stream.cc#L5215)、[查找任务](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/stream_capture.cc#L78)、[结束更新](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_session.cc#L459)、[异步限制](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/15_model_running_instance_management.md#L529)

## 模型级参数更新

任务组使用 `StreamTaskGroupStatus` 和任务组的更新标记。模型级参数修改使用 `RtCaptureModelStatus`。

`aclmdlRITaskSetParams` 和 `aclmdlRIUpdate` 为试验特性，后续版本可能变更，不支持应用于生产环境中。

1. `CheckCaptureModelForUpdate` 检查 Software SQ 能力以及任务所属的模型，要求绑定顶层捕获模型。`CanUpdate()` 只判断状态是否为 `READY` 或 `UPDATING`。[模型检查](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model_utils.cc#L343)、[状态条件](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/model/capture_model.hpp#L139)
2. `aclmdlRITaskSetParams` 通过前置检查后，`TaskSetParams` 将模型置为 `UPDATING`，缓存新参数并登记待更新任务。分配更新信息或缓存参数失败会把模型置为 `FAULT`。[缓存参数](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_standard_soc.cc#L1380)
3. `aclmdlRIUpdate` 通过能力检查后，模型处于 `READY` 时直接返回成功。处于 `UPDATING` 时，若轮询后模型仍在运行，则清空待更新任务并置为 `FAULT`。否则先应用缓存参数，再调用 `CaptureModel::Update()`，成功转为 `READY`，失败转为 `FAULT`。其他模型状态会触发更新失败并转为 `FAULT`。[应用更新](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v100/api_impl_aclgraph.cc#L332)、[运行状态复查](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L199)

## 适用条件与失效边界

- 只更新外部 Event Record 任务且更新后仍为 Event Record 时，设置参数后直接调用 `aclmdlRIExecuteAsync`。此时调用 `aclmdlRIUpdate` 会导致模型状态异常。[接口约束](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/15_model_running_instance_management.md#L2022)、[执行前检查](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L1049)、[执行前准备](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/capture_model.cc#L1230)
- 在 v100 的 `UpdateCachedParamsToTask` 中，已禁用的任务和 SIMT Kernel 任务会跳过参数应用，SIMT Kernel 保留已加载的参数。[按任务类型处理缓存](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/feature/aclgraph/v100/api_impl_aclgraph.cc#L288)

## 相关知识

- [ACL Graph 捕获-执行分离模型与整体架构](overview.md)——捕获入口与对象总览
- [捕获模式与状态机](capture_modes_and_status.md)——模型运行状态及 READY、UPDATING、FAULT 的判定
- [Stream SQ/CQ 异步执行与任务回收机制](../stream_sqcq_async_mechanism.md)——AllocTask 的 TaskGroup 更新分支
