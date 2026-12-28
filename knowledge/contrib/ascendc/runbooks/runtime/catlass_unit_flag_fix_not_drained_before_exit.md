---
type: Runbook
title: CATLASS unit-flag 析构不等待 FIX 写出：核退出前排空流水
description: arch22 上 CATLASS BlockMmadTla 在 unit-flag 模式下析构时不等待最后一次 FIX 写出（非 unit-flag 模式会 WaitFlag<FIX_M>）；AIC 分支末尾加 PipeBarrier<PIPE_ALL> 排空流水，避免输出写回与核退出或下一次任务竞态。MlaEpilogue 在 Ascend 910_9382 上的处理与回归结果。
tags:
- task.debugging
- topic.implementation.synchronization
- topic.programming_model.execution_unit.cube
- topic.precision
status: stable
sources:
- resource: https://gitcode.com/Ascend/flashinfer-ascend/merge_requests/174
  role: evidence
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/csrc/kernels/models/deepseek_v4_1/mla_epilogue_a3/op_kernel/mla_epilogue.cpp
  role: implementation
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/csrc/kernels/models/deepseek_v4_1/mla_epilogue_a3/op_kernel/arch22/mla_epilogue_gemm_large.h
  role: implementation
- resource: https://gitcode.com/cann/cannbot-knowledge/issues/209
  role: evidence
created_at: '2026-12-24T12:20:00Z'
updated_at: '2026-12-25T07:02:42Z'
platforms:
- a3
---

# CATLASS unit-flag 析构不等待 FIX 写出：核退出前排空流水

## 适用场景

arch22 上使用 CATLASS `BlockMmadTla` unit-flag 模式的 MIX kernel，输出写回与核退出或下一次任务之间可能出现竞态（偶发错，或下一次 launch 读到未写完的数据）时使用；也适用于把非 unit-flag 的 kernel 改成 unit-flag 之后复查退出路径。

## 症状

输出写回与核退出或下一次任务竞态：偶发错，或下一次 launch 读到未写完的数据。MlaEpilogue 没有单独观测到由这一条引起的失败，这张卡是源码层面的缺口和兜底处置。

## 触发条件

`MmadPingpong` 的 `ENABLE_UNIT_FLAG=true`，且 AIC 分支在最后一次 `BlockMmadTla` 析构后直接退出，没有排空流水。

## 根因

CATLASS `BlockMmadTla` 在 unit-flag 模式下析构时不等待最后一次 FIX 写出；非 unit-flag 模式会 `WaitFlag<FIX_M>`。unit-flag 路径依赖硬件 unit-flag 协议，析构不再显式等 FIX。

## 修复

AIC 分支末尾（所有 GEMM 做完之后、核退出之前）加 `PipeBarrier<PIPE_ALL>()`。`mla_epilogue.cpp` 的 AIC 分支是第 60–100 行，第 97–99 行（固定提交 `33ed4c96`）：

```cpp
// unit-flag 模式下 CATLASS 的 BlockMmadTla 析构不等待最后一次 FIX 写出完成（非 unit-flag 模式会
// WaitFlag<FIX_M>）；核退出前排空流水，避免输出的 FIX 写出与核结束 / 下一次任务竞态。
PipeBarrier<PIPE_ALL>();
```

四个调度档（`SCH_MODE` 0/1/2/3）共用这一个出口。`mla_epilogue_gemm_large.h` 第 190 行另有一处 `PipeBarrier<PIPE_ALL>()`，用途不同：权重自转换的 L1 槽排空后让 GEMM1 复用 L1。

## 验证信号

- （来源平台：Ascend 910_9382；证据等级：artifact_verified）最终版本整体回归：官方数值 7 项、图捕获 10 项通过；T=8/97/481/16385 连续下发结果逐位一致。
- （来源平台：Ascend 910_9382；证据等级：artifact_verified）2000 轮图重放与普通调用交错（16000 次重放 + 16000 次普通调用）0 不一致。
- （来源平台：Ascend 910_9382；证据等级：tool_observed）2026-11-24 的静态审查只把"析构没等 FIX_M"列为待查假设，没有单独做探针；不要把它当作已证明的根因。

## 失效边界

- 证据来自 Atlas A3（Ascend 910_9382，arch22）上使用 CATLASS 的 MlaEpilogue；A2 共用 arch22 源码。
- 非 unit-flag 模式仍要遵守"FIX 写出完成后再退出或覆盖输出"的通用事件规则。
- `PipeBarrier<PIPE_ALL>` 是全流水排空，放在分支末尾，不要放进内层 tile 循环。

## 相关知识

- [CATLASS unit-flag 分支的 l0CEventList 首项未初始化](catlass_unit_flag_l0c_event_list_uninitialized.md)：同一 unit-flag 模式的另一个问题。
- [第二次 launch 卡死时排查 event 配平](event_credit_not_balanced_second_launch_hang.md)
- [V220 cube/AIC GEMM must NOT Fixpipe directly to the fp16/bf16 OUTPUT tensor](../../../../ops/ascendc/runbooks/compilation/pb_42_v220_cube_aic_gemm_must_not_fixpipe_directly_to_th.md)
- [Fixpipe L0C→GM dstStride unit is PER-FORMAT](../../../../ops/ascendc/runbooks/compilation/ol_279_fixpipe_l0c_gm_dststride_unit_is_per_format_elemen.md)
