---
type: "Runbook"
title: NYST-B 双任务交错快道触发 AICore 异常，整条判负
description: 同单元两个 64 行任务的 B 核交错（共享 KL/TB、交错 S1/softmax/PV）在奇数行块+尾行 1 的 case40 崩溃；补 L0A 重载前的 Mmad 闭合后守卫版仍不被采纳，路线回退。
tags: [task.debugging, topic.memory, topic.attention]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/mmad_compute/Mmad.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/sync_control/intra_core_sync/SetFlag_WaitFlag_ISASI.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-07T15:49:00Z'
platforms: ["310p"]
---

# NYST-B 双任务交错快道触发 AICore 异常，整条判负

## 现象

为削减 NYST 出口核（B）的串行空泡，实现“同单元相邻两个 64 行任务交错”：第二次 QK 与第一次 softmax 重叠、第一次 PV 与第二次 softmax 重叠，KL/TB 每对只装载一次（仅 Lp=dp=64）。6 例 smoke 通过、9/14/29/34/49 误差与基线逐位一致。但把 mixed 门跑到 case40（`q=[2,10,769,64]`、nl=3，奇数行块、尾行 1）时崩溃：

```
RuntimeError: npuSynchronizeDevice ... error code is 507015
[Error]: The aicore execution is abnormal.
```

（会话消息把该异常描述为 `op75_nyst_b_310p` 的 `0x26` AICore 异常；工具回执里的错误码是 507015 + aicore abnormal。）同一批 case34 在 quick 里也出现候选臂大幅变慢、参考臂同时异常（远低于正常值）的样本，导致整份作废。

## 适用场景

- 工程形态：kernel 直调（raw-launch），出口核按任务（unit×row-block）循环，手工管理 L0A/L0B 槽与事件。
- API 路径：`Mmad` + `LoadData`（L0A/L0B）+ `HardEvent::M_S`/`MTE1_M`/`MTE3_MTE1`。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002）+ CANN 9.1.0（上板实测）。
- 适用粒度：`same_operator`（NYST-B 双任务流水）。
- 路线优先级：`banned`（双任务交错快道）。
- 不适用/未验证：单任务 B 核（既有形）不受影响。

## 尝试与回退（negative_result）

尝试（逐字，`runPairB` 的核心装载段）：

```cpp
    // P121-adapted: 同单元相邻两个 64 行任务交错。S1 与 softmax0、PV0 与
    // softmax1、PV1 与出口0 重叠；KL/TB 每对只装载一次。仅 Lp=dp=64，
    // 四个独立 [64,64] L0C 槽，不采用已判负的 M=128/L0C 形。
    auto runPairB = [&](int32_t task) __aicore__ {
        ...
        DataCopy(l1aQ[0], gmQ[qBase0], ndQ);
        SetFlag<HardEvent::MTE2_MTE1>(ev21);
        DataCopy(l1aQ[M64 * KCH], gmQ[qBase1], ndQ);
        SetFlag<HardEvent::MTE2_MTE1>(evPF);
        WaitFlag<HardEvent::MTE2_MTE1>(ev21);
        WaitFlag<HardEvent::MTE2_MTE1>(evPF);
        PipeBarrier<PIPE_ALL>();
        LoadData(l0a[0], l1aQ[0], pA16);
        SetFlag<HardEvent::MTE1_M>(ev1M);
        WaitFlag<HardEvent::MTE1_M>(ev1M);
        LoadData(l0a[M64 * KCH], l1aQ[M64 * KCH], pA16);
        ...
```

针对崩因的守卫尝试（在 `stageP` 的 L0A 重载前闭合另一任务的 Mmad，逐字）：

```cpp
            SetFlag<HardEvent::MTE3_MTE1>(evZa2);
            WaitFlag<HardEvent::MTE3_MTE1>(evZa2);
            // m200: 另一任务的 Mmad 正在使用相邻 L0A/L0B 窗口时，先闭合
            // M→S，再重载本槽；保留此前 softmax/Cast/strip 的重叠。
            if (slot == 0) {
                WaitFlag<HardEvent::M_S>(evMS2);
            } else {
                WaitFlag<HardEvent::M_S>(evMS);
            }
            LoadData(l0a[slot * M64 * KCH], l1aQ[slot * M64 * KCH], pA16);
```

观察与边界：守卫版（candidate6）在 case40 的 7 例复验中仍未被采纳（agent 判定“没有保留价值”）；双任务快道在 case29 无收益、case34 出现整份 quick 作废的异常样本。最终回退到不含该快道的 candidate4，重建后的 `.so` 与已测 binary 逐字节一致。

## 设计决策

- 失败后没有继续“加更多屏障/换槽”：该形态同时出现崩溃与异常计时，继续投入无法区分“竞态”与“测量污染”。
- 回退到已验证检查点（candidate4）并核对 SHA256，确保 quick/精度/mixed 三者对应同一二进制。
- `banned`：同单元双任务交错不作为出口核优化路线。

## 系统信息

- 工具链：CANN 9.1.0 / Ascend310P3；`OP75_LIB` 可绑定候选 `.so`。
- 相关文件：`kernel/op75_nyst_b_310p.cpp`（`runPairB`、`stageP`）、`kernel/op75_nyst_a_310p.cpp`（双单元 s3）。
- 探针：`--cases 9,14,15,29,34,49` 定向 + mixed 全量（case40 是暴露点）。

## 预防

- 任务内交错必须逐槽核对“写者/读者”与事件；尤其 L0A/L0B 槽在不同任务间复用时，重载前要闭合上一个使用者的 Mmad。
- 崩溃与异常计时同时出现时，先把采集作废（单二进制、单负载）再判定，否则会把测量污染当内核问题。

## 验证信号

来源：op75 第 2 轮 A 变体（多单元流水），双任务 B 快道在 mixed 的 case40 崩溃后回退。

- 崩溃：`AclrtSynchronizeDeviceWithTimeout, error code is 507015` + `The aicore execution is abnormal`（来源平台：310p；证据等级：tool_observed）。
- 该候选在 smoke/定向 6 例上与基线误差逐位一致，但 mixed case40 崩溃（来源平台：310p；证据等级：tool_observed）。
- 回退后重建 `.so` 的 SHA256 与已测 candidate4 一致（`cf6801ad…cccc63`），最终 50/50、mixed 43/50 基于同一二进制（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只覆盖 Lp=dp=64；Lp=128/其它形状未尝试该快道。
- 未验证场景：若把两任务的 L0C/L0A/L0B 完全隔离（更多槽、更少重叠），是否能稳定（本 trace 未做到）。
- 未决项（优先）：**复现并追根因到机制层**——case40 的崩溃究竟落在“L0A 重载窗口”“尾行 1 的 P staging”还是“KL/TB 复用”，守卫版未闭环。

## 坏实践

- 用 6 例 smoke 通过就接纳任务内交错；该形态的崩溃只在特定奇偶行块/尾行形状出现。
- 在同一轮里既改快道又采 perf，出现异常样本后才发现整份数据不可用。

## 误诊

- 消息层把崩因标为 `0x26`，与工具回执的 507015 不一致；两者都指 AICore 异常，但错误码口径需以回执为准（agent_reported 与 tool_observed 的差异）。
- 一度把 case34 的候选臂耗时当作“快道收益反转”，随后发现参考臂也异常（远低于正常值），属采集污染（agent_reported）。
