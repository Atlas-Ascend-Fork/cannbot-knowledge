---
type: "Runbook"
title: NYST-B softmax 宽度不能紧致到 16/32，64 起才可用
description: 为 L≤16 的用例把 B 核 s1/PV/softmax 宽度按 2 幂紧致到 16/32 后，16/32 档在 5 个用例出现确定性大误差，64/128 档正常；小 N/K 的 cube/读出组合不能这样收缩。
tags: [task.debugging, topic.precision, topic.attention]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_load/LoadData_3D.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-04T01:47:01Z'
platforms: ["310p"]
---

# NYST-B softmax 宽度不能紧致到 16/32，64 起才可用

## 现象

L≤16 的 Nystrom 用例仍对 64 个 landmark 做 s1/PV 与 softmax，浪费明显。于是把 B 核的 softN（B 侧 NZ 宽度）按 2 的幂紧致到 16/32/64/128（只为已零垫的列之外的有效 K 建视图，KL/TB 的源行距仍为 Lp）。跑精度：16/32 档在 case9/14/15/29/49 全部出现**确定性大误差**，而 64/128 对照例通过；同一候选的 case15（Dp=128、PV k=16）与 case9（softN=32）都失败。整条 softN 路线回退。

## 适用场景

- 工程形态：kernel 直调；B 核（流式出口核）做 `s1 = QKᵀ → softmax → PV`，B 侧操作数按 NZ 宽度装载。
- API 路径：`LoadData3DParamsV2Pro`（`extConfig` 里带 n 宽度）+ `Mmad` + L0C 读出；KL/TB 源行距 = Lp，目的 NZ 宽度 = softN。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002）+ CANN 9.1.0（上板实测）。
- 适用粒度：`same_operator`（NYST-B 出口核的宽度选择）。
- 路线优先级：`banned`（softN<64）；64/128 为既有可用形。
- 不适用/未验证：其它算子的窄 N cube 乘积未验证；未追到“为何 16/32 错”的硬件机制。

## 尝试与回退（negative_result）

尝试（逐字，来自 B 核 out 相改动）：

```cpp
        // ---- out = k1·tB: softN 键块循环, B 侧 TB [dp, softN] ----
        LoadData3DParamsV2Pro pAP = pA16;
        pAP.extConfig = (static_cast<uint64_t>(M64) << 16) |
                        static_cast<uint64_t>(pvK);
        for (int32_t kb = 0; kb < softN; kb += KCH) {
            if (softN <= KCH) {
                PipeBarrier<PIPE_V>();
                Cast<half, float>(a16, pf, RoundMode::CAST_NONE, validRows * pvK);
            } else {
                ...
            }
            ...
            for (int32_t c = 0; c < pvK / 16; ++c) {
                DataCopy(l1aP[c * M64 * 16], a16[c * 16],
                         DataCopyParams(static_cast<uint16_t>(validRows), 1,
                                        static_cast<uint16_t>((pvK - 16) * 2 / 32),
                                        0));
            }
            ...
            LoadData(l0a[M64 * KCH], l1aP, pAP);   // P 先进 L0（独立预取缓冲）
```

观察：softN=16/32 档在 case9/14/15/29/49 确定性大误差；64/128 档（同候选的对照）通过。曾把启用条件收紧为 `Dp=64 && Sp≤1024 && L≤32` 仍无法让 16/32 档通过，最终整条 softN 从源码移除。

## 设计决策

- 采信“2 的幂宽度”以避免非 2 幂归约树陷阱（折半树只覆盖 2 的幂车道），这一步本身是对的；但把宽度降到 16/32 后 cube/readout 组合超出已验证面。
- 回退而不是继续调 `extConfig`/步长：同候选里 64/128 档全过，说明失败与“窄 N 的 cube/读出组合”绑定，继续在 16/32 上试探无法保证跨形状可用。
- `banned`：NYST-B 的 softN 不降到 64 以下；64/128 保持既有形。

## 系统信息

- 工具链：CANN 9.1.0 / Ascend310P3。
- 相关文件：`kernel/op75_nyst_b_310p.cpp`（s1/PV 的 softN 视图）。
- 探针：定向 case9（softN=32）、case15（Dp=128、PV k=16）、case34/36（64/128 对照）。

## 预防

- 缩小 cube 乘积的 N/K 宽度前，先用最小 probe 验证该宽度下 `LoadData3D`/`Mmad`/L0C 读出的组合；不要直接在全量候选里试。
- 用“同候选内 64/128 对照通过、16/32 失败”的成对证据判断是宽度问题而不是数值敏感。

## 验证信号

来源：op75 第 2 轮 B 变体（case7/14 双键块与中小形状固定成本），softN 候选在定向精度上判负后整体回退。

- softN 16/32 档在 case9/14/15/29/49 确定性大误差，64/128 对照通过（来源平台：310p；证据等级：tool_observed）。
- 回退 softN 后，最终候选（nsfix）全量主精度 50/50 PASS、mixed 43/50（失败集与基线一致）（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 本卡只否定 `softN<64`；`softN=64/128` 的紧致（相对 `Lp`）在长 Sp 上也无收益（case49 持平）。
- 未验证场景：A2/A3 上窄 N（16/32）的 cube 乘积是否可用（未验证，推断可能可以）。
- 未决项（优先）：**复现并追根因到机制层**——16/32 宽度下 `LoadData3D` 的 `extConfig` n 字段、`Mmad` 的 n=16/32 与 L0C 读出（含 32KB 足迹）之间到底哪一环出错，本 trace 只到“确定性大误差”为止。

## 坏实践

- 把“只删零垫列”当成纯搬运优化：它同时改变了 cube 乘积的 N 维度，属于数值路径改动。
- 在默认 quick 不含 L≤32 的形状时，用主精度 50/50 推断 softN 可用（主精度里这些例是 2×ref 门，可能仍过）。

## 误诊

- 先怀疑“紧致视图的地址计算错（KL/TB 源行距）”，反复核对源行距仍失败，最终按“64/128 对照通过”判为宽度组合问题（agent_reported）。
