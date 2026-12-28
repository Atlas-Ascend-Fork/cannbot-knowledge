---
type: Runbook
title: 第二次 launch 卡死时排查 event 配平
description: 第二次 launch 起卡死时，按 event/flag 配平逐分支排查：只回收已预置或已发出且尚未消费的信用，未产生事件的空槽不要额外等待，空闲分支仍需完成协议要求的跨核通知。MlaEpilogue 没有该根因单独复现的记录，本卡是排查方向。
tags:
- task.debugging
- topic.implementation.synchronization
- topic.implementation.resource_lifecycle
status: stable
sources:
- resource: https://gitcode.com/Ascend/flashinfer-ascend/merge_requests/174
  role: evidence
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/csrc/kernels/models/deepseek_v4_1/mla_epilogue_a3/op_kernel/mla_epilogue.cpp
  role: implementation
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/csrc/kernels/models/deepseek_v4_1/mla_epilogue_a3/op_kernel/arch22/mla_epilogue_nzconv.h
  role: implementation
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/csrc/kernels/models/deepseek_v4_1/mla_epilogue_a3/op_kernel/arch22/mla_epilogue_gemm_large.h
  role: implementation
- resource: https://gitcode.com/cann/cannbot-knowledge/issues/209
  role: evidence
created_at: '2026-12-24T12:20:00Z'
updated_at: '2026-12-28T07:01:21Z'
platforms:
- a3
---

# 第二次 launch 卡死时排查 event 配平

## 适用场景

arch22 MIX kernel 第一次 launch 正常、第二次起卡死时使用。

## 症状

第一次 launch 正常，第二次起卡死。

## 根因

event/flag 没有配对回收：Init 预置的信用没有消费，或者内核出口没有归还。

## 排查与修复

逐分支核对实际发出的 Set、等待和退出时未消费的事件。只回收已预置或已发出且尚未消费的信用，未产生事件的空槽不要额外等待。空闲分支仍需完成协议要求的跨核通知。

MlaEpilogue 里可对照的三处（固定提交 `33ed4c96`）：`mla_epilogue_nzconv.h` 第 52–58 行只分配事件 ID 并把两个 `pending_` 置为 false，第 208–217 行的 `Drain()` 只对 `pending_` 为真的槽执行 `WaitFlag`；`ConvW1Private` 在第 96–98 行对超出参与核数的 `aicIdx` 直接返回，外层仍执行跨核通知；`mla_epilogue.cpp` 第 97–99 行的 `PipeBarrier<PIPE_ALL>` 用于排空 FIX 写出，不能作为某个 Set/Wait 已配对的证据。

## 验证信号

- （来源平台：Ascend 910_9382；证据等级：artifact_verified）按此配平的最终版本：2000 轮图重放与普通调用交错（16000 次重放 + 16000 次普通调用）0 不一致；T=8/97/481/16385 连续下发结果逐位一致。

## 失效边界

- 本卡是排查方向：MlaEpilogue（Atlas A3，arch22，使用 CATLASS）的最终版本回归通过（见验证信号），但没有该根因单独复现的实验，也没有失败与修复的对照。
- "第二次起卡死"先怀疑自己的收尾（信用未配平），再怀疑设备状态。
- 其他挂死根因见相关知识里的排查卡。

## 相关知识

- [BlockMmad 单次调用的 N 超过 tile 宽度导致挂死（507014）](block_mmad_n_wider_than_tile_hang_507014.md)：另一类挂死，附 507014 的鉴别诊断清单。
- [CATLASS unit-flag 析构不等待 FIX 写出：核退出前排空流水](catlass_unit_flag_fix_not_drained_before_exit.md)
