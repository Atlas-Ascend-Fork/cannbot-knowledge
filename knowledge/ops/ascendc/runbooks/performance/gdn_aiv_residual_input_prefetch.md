---
type: Runbook
title: "GDN D64 AIV vInner 提前 CopyIn 与 Cube 发布重叠（950DT）"
description: "在每个 AIV 等 residual 前，把一条与等待无关的既有 vInner GM→UB CopyIn 提前排队，DeQue 仍留在跨核 wait 后；GDN 原双叶 P11 通过，完整调用 1390.6510us→1328.2810us。前提是输入已由前阶段发布、队列槽空闲且各行归属不重叠。"
tags: [task.implementation, topic.performance.optimization.optimization_overview, topic.data_movement, topic.implementation.synchronization]
status: stable
sources: []
created_at: '2026-11-26T11:00:00Z'
updated_at: '2026-12-03T10:43:00Z'
platforms: ['950']
aliases: ["vInner 预取"]
---

# GDN D64 AIV vInner 提前 CopyIn 与 Cube 发布重叠

> **收录形态说明**：本卡为**轨迹沉淀 Runbook**，按仓规可用 `sources: []`，正文保留与结论强度匹配的触发、判别点、逐项核对与实测身份（原双输出 11 次原精度调用、`W3R5` 八次调用、八组输出与证据 SHA）。取 `stable` 的理由是**结论有充分实测身份与独立复核**（`4.48%` 明确收益、`16/16` 叶与可核 SHA），**不是因为来源私测而更可靠**。

## 适用场景

- 适用平台与范围：Ascend950DT / CANN 9.2.0 的 Cube/AIV 混合 chunk 递推；仅覆盖 `kIsFp32` 对应的 FP32 state 路线且 gOptional、Dk=Dv=chunkSize=64、序列长度整除 64（即源码 `useLocalState_` 门），且待提前的 GM→UB 输入与当前跨核等待无依赖、队列槽在提前搬运前已空闲、两个 AIV 的行归属不重叠。
- 验证来源：GDN B1/T8192/H32/D64/C64，原双叶 P11 PASS_P3（11/11），完整 W3R5 八次调用逐调用求和（R49 1390.6510us → R51 1328.2810us，少 62.3700us / 4.48495%）。

## 触发与判别点

Cube/AIV chunk 递推中，AIV 在 `CrossCoreWaitFlag(0x2)` 后才从 GM 读 `vInner`，再做 `initial + StateDeltaUb`、BF16 Cast 和发布。该 GM 输入由前阶段生成，不依赖当前 residual Mmad；等待后才发起搬运会把可重叠的 MTE2 暴露在 AIV 发布段。R50 仅提前 residual/attention 的 AIC 发布没有可选收益，见 [residual 先发布负例](gdn_residual_first_mte2_reorder_no_gain.md)。

## 可复用改法

只移动一条**既有** `CopyIn<float>(vInner[offset], 32, 64)` 到 `CrossCoreWaitFlag(0x2)` 前；`inQueue_.DeQue`、Add、Cast 和 `vInnerBf16` 发布仍位于 wait 后。不要增加第二条并发 DataCopy；单 AIV 多copy带宽倍增并无可移植保证，见 [MTE2 parallel channels](../../concepts/mte2_parallel_channels.md)。

采用前逐项核对：

- Stage1 与 Stage2 间的阶段发布已覆盖 `vInner`，提前读不会看到未完成数据。
- state 输入已 `FreeTensor`，inQueue 槽在提前 CopyIn 前空闲；DeQue 保留原 MTE2→V credit。
- 两个 AIV 以 `subBlock` 各读不相交的 32×64 FP32 行，`StateDeltaUb` 与输出行归属不变。
- `vInnerBf16` 的最后读者仍是后续 state-update Mmad，FP32 门控、FP32 终态和同 head chunk 顺序不改。

## 八组输出与地址覆盖

P1/P2/P3 与 R1–R5 共八组完整双叶保存输出，按原 FP64 gold、mixed-ULP 与 full-output contract 复评，16/16 叶及非零哨兵均通过（证据 SHA `eb32641b81300bea144a2bcdfc095a5e3dbe317fa8b7bed56aec1649b4ff5b90`）。每个 head/chunk/subBlock 的输入起点为 `nvId*Sp_*Dv_ + length*Dv_ + subBlock*32*Dv_`，长度固定为 `32*Dv_=2048` 个 FP32 元素：两个 AIV 分别覆盖 `[0,2048)` 与 `[2048,4096)`，下一 chunk 整体前进 4096，下一 head 前进 `Sp_*Dv_`。因此 32 heads × 128 chunks × 2 half-panels 的 16,777,216 个输入元素恰好各读一次，无重叠、无跨 head/token 写入。该地址枚举与原八组输出同时成立，不能仅凭提前 CopyIn 推导其他布局也成立。

## 实测结果与边界

Ascend950DT、CANN 9.2.0，GDN B1/T8192/H32/D64/C64、128 个同 head 顺序 chunk，BF16 输出与 FP32 终态：

- 原双叶 P11 为 PASS_P3，11/11。
- 原完整 W3R5 为 8 次调用、32 个 task 行，丢弃前三组冷行，逐调用求和 Transpose、prepare、chunk core。
- R49 为 1390.6510us / 1.279256257% MFU；R51 为 1328.2810us / 1.339324279% MFU，少 62.3700us（4.48495%）。10% 目标仍未达。

该收益只覆盖上述 local-state FP32/gOptional、Dk=Dv=C64 且序列长度整除 64 的路线。未验证非 local-state、BF16 state、其他形状或 CANN 版本；输入若依赖正在等待的 Cube 结果、队列槽仍占用或行归属重叠，不得照搬。收益幅度不来自原 950PR/CANN9.0 MTE2 probe，必须以本实现的原 P/F 复核。

**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`AIV 等 residual CopyIn 提前`、`CrossCoreWaitFlag 前 vInner 预取`、`CrossCoreWaitFlag 前 预取`、`单 DataCopy 计算重叠`
