---
type: "Runbook"
title: 用 1/0 掩码平面替代逐行 Select 屏蔽垫列
description: Lp=64 时 KL 垫列在 exp 前恒为 0，exp(0)·0 与 exp(NEG_BIG) 同为精确 0；用一次性掩码平面 + 全平面 Mul 替代每任务 64 次逐行 Select，数值逐位不变。
tags: [task.optimization, topic.attention, topic.precision]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/adv_api/tensor_transform/Broadcast.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/compare_and_select/Select.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-04T01:50:21Z'
platforms: ["310p"]
---

# 用 1/0 掩码平面替代逐行 Select 屏蔽垫列

## 现象
NYST-B 的 softmax 在 Lp=64 时对每个任务做 64 次逐行 `Select`：把 landmark 列 ≥ L 的位置填 `NEG_BIG`，避免垫列进入 exp/行和。分相 profiling 显示 NYST-B 的 scalar 占比约 69.5%（`GetValue`/`SetValue`/逐行小向量），逐行 `Select` 是固定开销之一。目标是在**不改变有效列数值**的前提下把 64 次逐行操作降为一次平面操作。

## 适用场景

- 工程形态：kernel 直调（raw-launch），softmax/掩码用 `Select` + `NEG_BIG` 屏蔽垫列。
- API 路径：`Duplicate` + `Compare` + `Select` + `Broadcast<float,2,0>` + `Mul`。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002）+ CANN 9.1.0（上板实测）。
- 适用粒度：`same_operator`（NYST-B；FULL 同型也有收益）。
- 路线优先级：`recommended_fastpath`。
- 不适用/未验证：Lp≠64（需要不同掩码平面形状）时本 trace 未启用；不能用于“垫列在 exp 前不为 0”的场景。

## 根因/机制

`Select` 路线的语义是“把无效列替换为 `NEG_BIG`，再 `exp` → 0”。等价观察：Lp=64 时 KL 的垫列在 `exp` **之前**就是精确 0（host/kernel 的零填），因此 `exp(0) * 0 = 0` 与 `exp(NEG_BIG) = 0` 对有效输出的贡献完全相同。于是可以：

1. 在 kernel 初始化时一次性构造 1/0 掩码平面 `mv`（有效列 1、垫列 0，行方向广播）；
2. 热循环里 `Exp` 之后做一次 `Mul(pf, pf, mv, workPlane)`；
3. `Lp==M64` 时直接跳过逐行 `Select` 循环。

这样每任务省 64 次逐行 `Select`，且有效列的 `exp`/行和/归一化顺序完全不变。

## 解决配方

before（逐行 Select 屏蔽）：

```cpp
        for (int32_t r = 0; r < validRows; ++r) {
            Select(pf[r * Lp], mRow, pf[r * Lp], negRow,
                   SELMODE::VSEL_TENSOR_TENSOR_MODE, Lp);
        }
```

after（掩码平面构造 + Exp 后一次 Mul；`Lp==M64` 时不再逐行 Select）：

```cpp
    Duplicate(skVec, static_cast<float>(L), Lp);
    if (Lp == M64) {
        Duplicate(negRow, 1.0f, Lp);
        if (L < Lp) {
            Duplicate(negRow[L], 0.0f, Lp - L);
        }
        const uint32_t maskDstShape[2] = {M64, M64};
        const uint32_t maskSrcShape[2] = {1, M64};
        LocalTensor<uint8_t> maskTmp = oRow.ReinterpretCast<uint8_t>();
        Broadcast<float, 2, 0>(mv, negRow, maskDstShape, maskSrcShape, maskTmp);
        PipeBarrier<PIPE_V>();
    } else {
        Duplicate(negRow, NEG_BIG, Lp);
    }
    Compare(mRow, colIdx, skVec, CMPMODE::LT, Lp);   // landmark 列 < L 保留
...
        if (Lp != M64) {
            for (int32_t r = 0; r < validRows; ++r) {
                Select(pf[r * Lp], mRow, pf[r * Lp], negRow,
                       SELMODE::VSEL_TENSOR_TENSOR_MODE, Lp);
            }
        }
```

```cpp
        for (int32_t o = 0; o < workPlane; o += VCH) {
            Exp(pf[o], pf[o], (workPlane - o >= VCH) ? VCH : (workPlane - o));
        }
        if (Lp == M64) {
            // Padded KL columns are exactly zero before Exp; exp(0)*0 and
            // exp(NEG_BIG) both produce exact zero, with unchanged row order.
            Mul(pf, pf, mv, workPlane);
            PipeBarrier<PIPE_V>();
        }
```

FULL 分支同型（新增 `maskBuf`/`maskPlane`，`Exp` 后用掩码平面替换逐行 `Select`）。

## 设计决策

- 用 `Broadcast<float,2,0>`（src shape `[1,M64]`）构造行广播掩码，而不是在全平面每行都 `Duplicate`：一次广播即可得到 `[64,64]`。
- 只在 `Lp==M64` 启用：Lp=128 的掩码平面形状/对齐不同，本 trace 未验证，保持原 `Select` 路径（避免把“小形状成立”的等价推到未验证形状）。
- 不采用“全平面 Select”（已判负路径），只做 `Mul`。
- 属 `recommended_fastpath`。

## 系统信息

- 工具链：CANN 9.1.0 / Ascend310P3。
- 相关文件：`kernel/op75_nyst_b_310p.cpp`、`kernel/op75_full_310p.cpp`。
- 证据工具：分相 `op_summary`（`NYST-B` task_us 与 scalar/vec/mte2/mte3 占比）。

## 性能影响

- 同例同机对照（case29，s3+出口段）：NYST-B kernel 时间相对改造前下降约 40.8%，scalar 占比从约 69.5% 降到约 53.8%；NYST-A 基本持平（约 0.6%），pack 持平。参照路线 = 改造前的逐行 `Select` 版本（来源平台：310p）。
- 精度未退化：mixed 门 43/50，失败集与基线完全一致；case14 误差与基线逐值相同（见验证信号）。
- 未验证精度影响：无（逐位等价）。

## 验证信号

来源：op75 第 3 轮 A 变体（标量消除），掩码平面候选在代表例精度通过后采分相 op_summary 对比。

- case29 同卡分相：NYST-B 的同例 kernel 时间相对改造前下降约 40.8%，scalar 占比 69.5%→53.8%；NYST-A 基本持平（约 -0.6%）；pack 基本持平（来源平台：310p；证据等级：tool_observed）。
- 掩码平面候选的 case14 误差与基线逐值一致（同一 5.152e-4 量级），5 个关键例全通过（来源平台：310p；证据等级：tool_observed）。
- mixed 门 43/50，失败集合与基线完全一致（来源平台：310p；证据等级：tool_observed）。
- 该变体最终全量主精度 50/50 PASS（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 依赖“垫列在 exp 前精确为 0”；若零填值不为 0 或掩码需在 exp 前生效，则不能用 `exp·mask`。
- Lp=128 未启用（未验证，推断可用但需独立掩码形状）。
- 未决项：Lp=128/其它形状的掩码平面构造与收益未测。

## 坏实践

- 用“全平面 Select”替代逐行 Select（已判负路径），或为省 64 次 Select 而改归约顺序。
- 在未验证形状（Lp=128）上直接套用“小形状等价”。

## 误诊

- 先尝试“向量 `Div` 求倒数”被严重错误否决（倒数路径独立出错），随后才改为“保留标量倒数、只把 Select 换成 Mul”；两者根因不同（agent_reported）。
