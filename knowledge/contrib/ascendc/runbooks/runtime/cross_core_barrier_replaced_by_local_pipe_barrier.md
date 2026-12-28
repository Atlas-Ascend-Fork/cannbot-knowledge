---
type: Runbook
title: 把全核屏障换成本地 PipeBarrier 导致空闲核输出缺失
description: arch22 上 CrossCoreSetFlag<0,PIPE_FIX>(2) 加 CrossCoreWaitFlag<0,PIPE_MTE2>(2) 是全核屏障，本地 PipeBarrier 只约束本核，SyncAll<true> 只约束 AIV。23 核模拟实验里替换后漏掉 7 个空闲核的输出；上游与下游切分策略不同时用全核 barrier。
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
- resource: https://gitcode.com/cann/cannbot-knowledge/issues/209
  role: evidence
created_at: '2026-12-24T12:20:00Z'
updated_at: '2026-12-26T08:08:51Z'
platforms:
- a3
---

# 把全核屏障换成本地 PipeBarrier 导致空闲核输出缺失

## 适用场景

arch22 MIX kernel 里把跨核屏障换成本地 `PipeBarrier` 之后，部分核（尤其是空闲核）的输出错或缺失时使用。

## 症状

部分核的输出错或缺失；空闲核没有参与屏障。

## 根因

arch22 上 `CrossCoreSetFlag<0, PIPE_FIX>(2)` + `CrossCoreWaitFlag<0, PIPE_MTE2>(2)` 是全核屏障，本地 `PipeBarrier` 只约束本核；`SyncAll<true>` 是全体 AIV 屏障，不约束 AIC。

## 探针

23 核模拟实验里，本地 `PipeBarrier` 漏掉 7 个空闲核的输出。

## 修复

保留跨核 flag 屏障，不用本地 `PipeBarrier` 替代。本项目的做法是：上游与下游的切分策略不同时用全核 barrier，只有同一对 AIC/AIV 且所有者一致时才用点对点 flag。

## 验证信号

- （来源平台：Ascend 910_9382；证据等级：artifact_verified）修复后在目标 die 独占的条件下重跑数值与图捕获回归。
- （来源平台：Ascend 910_9382；证据等级：tool_observed）新增分核或 tile 后，用低核数配置验证正确性，并核对与 24 核逐位一致。

## 失效边界

- 证据来自 Atlas A3（Ascend 910_9382，arch22）上使用 CATLASS 的 MlaEpilogue；A2 共用 arch22 源码。
- 本卡的全核 barrier 是用户自管的 `CrossCoreSetFlag/WaitFlag`，证据来自配 CATLASS `BlockMmadTla` 的 kernel；与自带跨核同步的高层库（如 `MatmulImpl<>` 的 KFC 协议）混用手工 flag 会死锁，见相关知识里的 PB-34。

## 相关知识

- [a3/arch22 whole-device SyncAll<false>() MIX requires KERNEL_TYPE_MIX_AIC_1_1](../../../../ops/ascendc/runbooks/compilation/pb_57_a3_arch22_whole_device_syncall_false_mix_cube_vect.md)
- [MIX_AIC_1_2 AIC↔AIV cross-core handshake is DIRECTION-ASYMMETRIC](../../../../ops/ascendc/runbooks/compilation/pb_55_mix_aic_1_2_aic_aiv_cross_core_handshake_is_direct.md)
- [MatmulImpl with manual CrossCoreSetFlag/WaitFlag + MIX_AIC_1_2 deadlock](../../../../ops/ascendc/runbooks/compilation/pb_34_matmulimpl_with_manual_crosscoresetflag_waitflag_m.md)
- [CATLASS unit-flag 析构不等待 FIX 写出：核退出前排空流水](catlass_unit_flag_fix_not_drained_before_exit.md)
