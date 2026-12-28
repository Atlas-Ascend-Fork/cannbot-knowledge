---
type: Runbook
title: 关闭自动同步后缺 PipeBarrier PIPE_V 的偶发精度错误
description: 编译选项关闭自动同步（--cce-auto-sync=off）时，同一条 V 流水线上有 UB 依赖的相邻向量指令之间必须显式插入 PipeBarrier<PIPE_V>。MlaEpilogue 的 RoPE 链缺 7 处时，T≤96 与 T=481 偶发单行出错，热时段 12800 次调用里 116 次不一致，补齐后为 0；按 `r`、`c`、`out` 逐级比对定位首次出现差异的阶段。
tags:
- task.debugging
- topic.precision
- topic.implementation.synchronization
- topic.programming_model.execution_unit.vector
status: stable
sources:
- resource: https://gitcode.com/Ascend/flashinfer-ascend/merge_requests/174
  role: evidence
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/csrc/kernels/models/deepseek_v4_1/mla_epilogue_a3/op_kernel/arch22/mla_epilogue_rope.h
  role: implementation
- resource: https://gitcode.com/cann/cannbot-knowledge/issues/209
  role: evidence
created_at: '2026-12-24T06:36:00Z'
updated_at: '2026-12-28T07:55:22Z'
platforms:
- a3
---

# 关闭自动同步后缺 PipeBarrier PIPE_V 的偶发精度错误

## 适用场景

使用 `--cce-auto-sync=off` 编译的 arch22 kernel，在同一条 V 流水线上有 UB 依赖的相邻向量指令之间出现偶发、不能稳定复现的数值错误时使用。

## 症状

- 偶发、不能稳定复现的数值错误：只有个别 token 行出错。
- 该次探针观察到差异集中在 448..511、960..1023 列。因未记录比对张量和权重条件，不据此推断原因。若比对最终 out，特定稀疏权重可能保留这种列分布，稠密权重下误差可能传播到其他列。
- 小 T（T ≤ 96）与门界附近（T=481）更容易出现；连续大量调用的热时段更容易出现。

## 触发条件

编译选项 `--cce-auto-sync=off`，且同一条 V 流水线上相邻的向量指令之间存在 UB 依赖（后一条读前一条刚写的缓冲），中间没有 `PipeBarrier<PIPE_V>()`。

## 探针与定位

1. **逐级比对**：先比对 RoPE 后的 `r`，再查 GEMM1 的 `c` 和最终 `out`，找到首次出现差异的阶段。后面还有两次矩阵乘法，`r` 某一列的误差会按权重传到 `out` 的其他列，所以只凭最终输出的错误列不能排除 GEMM。
2. **热时段对照**：有屏障与无屏障两个构建（只差 `PipeBarrier<PIPE_V>`）各连续调用 10^4 次量级，统计不一致次数。MlaEpilogue 缺 7 处屏障时，12800 次调用里 116 次不一致；补齐后 0 次。
3. **不要先归因于外部**：偶发错误不能归因于外部进程或“同步 flag 抖动”，必须做交错压力测试。

## 根因

关闭自动同步后，编译器不再为同一 V 流水线上的 UB 依赖插入屏障。两条向量指令按序发射但可以重叠执行，后一条读到前一条尚未写完的缓冲。

## 修复

在有 UB 依赖的相邻向量指令之间逐条插入 `PipeBarrier<PIPE_V>()`。MlaEpilogue 的 RoPE 链补了 7 处。

## 验证信号

- （来源平台：Ascend 910_9382；证据等级：artifact_verified）修复后同一热时段探针 0 次不一致。
- （来源平台：Ascend 910_9382；证据等级：artifact_verified）图重放与普通调用交错：2000 轮（16000 次重放 + 16000 次普通调用）0 不一致。

## 失效边界

- 屏障不是越多越好：冗余屏障会拖慢向量流水（见相关知识），只补有 UB 依赖的位置。
- 证据来自 Atlas A3；机制适用于所有关闭自动同步的构建。
- 列号 448..511、960..1023 是该次探针的观测，不作为通用定位依据。

## 相关知识

- [V220 PipeBarrier<PIPE_V> coalescing](../../../../ops/ascendc/optimizations/p_p92_v220_pipebarrier_pipe_v_coalescing_remove_redund.md)：相反方向，删冗余屏障。
- [A4 Playbook: SetFlag/WaitFlag 事件同步保证精度](../performance/a4_pipeline_barrier.md)
