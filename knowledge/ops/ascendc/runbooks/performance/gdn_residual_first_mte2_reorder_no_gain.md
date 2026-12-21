---
type: Runbook
title: "GDN D64 residual 先发布与 MTE2 重排无可选收益（950DT）"
description: "在已有 next K/Q 与 kg 预取的 Cube/AIV 递推中，仅把 residual/attention Fixpipe 移到 MTE2 前并跳过末 chunk 预取，完整调用从 1390.6510us 变为 1391.3770us；不要在同一路线重复此重排，应改查 AIV 等结果后的独立搬运。"
tags: [task.testing, topic.performance.analysis, topic.implementation.debugging]
status: draft
sources: []
created_at: '2026-11-26T10:30:00Z'
updated_at: '2026-12-03T10:43:00Z'
platforms: ['950']

---

# GDN D64 residual 先发布与 MTE2 重排无可选收益

> **来源说明（2026-11-26）**：本卡内容来自车队私有实测/推理，暂无可公开复核的原始出处；以 draft 收录，待补可复核来源后回升。
>
> 保持 `draft` 的理由是**结论边界与证据强度**：`0.0522%` 的差异只有一臂一次运行、处于噪声范围，因此只限定其适用范围，**不把微弱负结果写成普遍结论**；`draft` 并不表示该负结果无效。

## 适用场景

- 适用平台与范围：Ascend950DT / CANN 9.2.0 的 Cube/AIV 混合 chunk 递推，且已有 next K/Q 独立 L1 槽与尾 key 的 MTE2 预取；仅用于判别该同源路线是否值得重复『先发布 residual/attention，再发 next K/Q 与 kg MTE2』这一重排。
- 验证来源：GDN B1/T8192/H32/D64/C64，原**双输出**（`BF16` 主输出 `O` 与 `FP32` 终态 `final_state`）**11 次原精度调用全部通过（11/11）**，且**3 次完整重复的精度输出稳定一致**；完整 **warmup 3 + repeat 5（共 8 次调用）**逐调用求和（R49 1390.6510us → R50 1391.3770us，多 0.7260us）。

## 触发与假设

Cube/AIV chunk 递推已有 next K/Q 独立 L1 槽和尾 key 的 MTE2 预取。假设把当前 residual 与 attention 的 L0C 发布移到这些预取之前，可让两个 AIV 更早消费，并略去末 chunk 的无效 next K/Q 预取，从而缩短整调用。

## 实测范围与结果

- 范围：Ascend950DT、CANN 9.2.0，GDN B1/T8192/H32/D64/C64，128 个同 head 顺序 chunk，BF16 输出与 FP32 终态；保留 FP32 门控、StateDeltaUb、两个 AIV 消费者及既有 L1 槽生命周期。
- 原双输出（`BF16` 主输出与 `FP32` 终态）：11 次原精度调用全部完成（11/11），3 次完整重复的精度输出稳定一致。
- 原完整 warmup 3 + repeat 5：8 次调用、32 个 task 行，丢弃前三组冷行后，每次调用求和 Transpose、prepare、chunk core。
- R49：1390.6510us，MFU 1.279256257%；R50：1391.3770us，MFU 1.278588760%。R50 多 0.7260us，没有可选收益，保留 R49。

## 可复用结论

在以上源路线和输入合同未变时，不要再次以“先发布 residual/attention，再发 next K/Q 与 kg MTE2”**与“跳过末 chunk 预取”这两项的组合**为候选。该候选同时改了这两项（`controlled_single_variable=false`），因此只证伪了该组合，**未单独证伪其中任一项**。指令先后本身不证明关键等待已重叠，也不证明末 chunk 少一次预取能改善整调用。下一判别点应移到 AIV 等 residual 后的实际发布段：找出与该等待无关的一条既有 GM→UB 输入搬运，核对队列 credit 后尝试让它与 Cube 计算重叠，而不是增加多路并发 DataCopy。

同步约束仍需逐项验证：L0C 的就绪与双 AIV 消费、下一写覆盖前的反向 credit、每个 L1 槽的最后读者，以及首/末 chunk 的预取存在性。参见 [L0C 经 SPLIT_M 直通 UB](../../../catlass-dsl/guides/implementation_patterns/l0c_to_ub_split_m.md) 和 [跨执行引擎 Credit 与 Publication](../../../catlass-dsl/concepts/cross_engine_credit_and_publication.md)。

## 失效边界与验证信号

0.7260us 是本次同合同运行差，不据此宣称普遍变慢、统计显著回归或“发布已完全重叠”。该负例不否定其他 AIV 发布优化，也不覆盖其他形状、dtype、CANN 版本或没有既有预取的实现；10% MFU 目标仍未达到。复核时必须绑定实际 source/DSO、原双叶精度与完整逐调用 task 表，不能只比较 chunk-core 子项或一次 Event。

**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`residual 先发布 没有提速`、`Fixpipe MTE2 重排 无可选收益`、`residual 先发布 与 跳过末 chunk 预取 组合`、`AIV 等结果 发布段 优化`
