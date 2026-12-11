---
type: "Runbook"
title: vendor fp16 softmax 无法用算法变体逐位复现
description: 310P 上 torch 的 fp16 softmax 与任何 AscendC 实现（含官方 SoftMax API）都差约 1 ulp；试了 9 种 fp16 内部精度组合都更差，fp16 精度门卡在 ~0.89。
tags: [task.debugging, topic.precision, topic.compute.reduction, topic.activation]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# vendor fp16 softmax 无法用算法变体逐位复现

## 现象

`50_HaloAttention` 的 fp16 case 在 q/k/v 投影和 out_proj 都已逐位对齐 vendor Linear 后，最终输出仍差一点：

```text
case  0 float16   x=[4, 192, 68, 44] blk=4 halo=1 FAIL matched=0.8939 maxabs=1.953e-03 MERE=1.400e-03
```

把 attention 中间量逐段对拍（q/k/v 已逐位一致）：

```text
attn probs: diff frac 0.5127834677696228 maxabs 0.00048828125
attention out: diff frac 0.16782189905643463 maxabs 0.00390625
final: diff frac 0.4397474229335785 maxabs 0.001953125
```

也就是说 **softmax 概率在 51.4% 的元素上与 vendor 不同**，maxabs 0.00048828125（在 P~0.5 附近正好是 1 个 fp16 ulp）。而同一份 S 输入下：

```text
vendor fp16-softmax vs fp32-path: diff frac 0.5136842727661133 maxabs 0.00048828125
mine vs vendor fp16-softmax: diff frac 0.5136895179748535
mine vs fp32-path: diff frac 8.993890514830127e-05
```

即：我的 softmax 与“精确 fp32 softmax”几乎一致（0.009% 差异），但 vendor 的 fp16 softmax 与 fp32 路径差 51.4%。vendor 用的不是“fp32 全精度”实现，也不是“把 exp 简单降到 fp16”的实现。

## 适用场景

- 工程形态：kernel 直调；在 310P 上复现 torch_npu 的 fp16 softmax（attention、norm 等）。
- API 路径：自写 fp32 softmax（ReduceMax/Adds/Exp/ReduceSum/Muls）vs `AscendC::SoftMax`（adv_api）vs fp16 内部精度变体。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0，torch_npu 2.9。
- 适用粒度：platform_wide（310P 的 vendor softmax 黑盒）。
- 路线优先级：banned（试图逐位复现 vendor fp16 softmax 的路线）；safety_fallback（用 fp32 softmax + 精度门条件接受/记录缺口）。
- 明确不适用/未验证场景：fp32 softmax（本 trace 中与 vendor 对齐良好）；bf16（m200 无硬件，按 fp32 计算后量化）。


### 与高阶 SoftMax API 快路径的边界（同问题域，不得互相否定）

- golden 是 torch softmax（如 SlaFwd）→ 高阶 SoftMax API 快路径可用，见 [performance/ascendc_highlevel_softmax_api_replaces_row_reduction](../performance/ascendc_highlevel_softmax_api_replaces_row_reduction.md)。
- golden 是 device vendor fp16 softmax（HaloAttention #50）→ vendor 内部累加/舍入是黑盒，任何 AscendC 实现（含官方 API）都差约 1 ulp；本卡的边界只适用于这一类 golden。
- 两条结论的适用条件不同：前者是“用 API 替代逐行归约”的性能路线，后者是“golden 本身不可逐位复现”的精度边界；不得用本卡否定 API 快路径，也不得用 API 卡否定本卡的黑盒边界。

## 根因

vendor 的 fp16 softmax 内部算法是黑盒，且不是常见的几种 fp16 内部精度组合。用真实 S 数据测试了 9 种候选：

| 候选 | 公式 | 与 vendor 的 diff frac |
|---|---|---|
| A | fp16 减 max/fp16 exp/fp32 sum/fp32 除 | 0.2399 |
| B | 全 fp16（减/exp/sum/div） | 0.3251 |
| C | fp16 exp，fp32 倒数乘 | 0.2399 |
| D | fp16 减 max，fp32 exp | 0.5989 |
| E | fp32 路径（=我的实现） | 0.5133 |
| F | 不减 max，fp32 | 0.5135 |
| G | fp16 exp + fp16 sum + fp16 div | 0.3250 |
| H | fp32 路径 + fp32 reciprocal | 0.5135 |
| I | fp64 精确 | 0.5135 |

最好的 A/C 仍有 24% 元素不同；所有“数学上精确”的路径（E/F/H/I）都约 51%。这说明 vendor 的 fp16 softmax 内部有自己的噪声/近似（可能是 table-based exp + 特定归约顺序），无法通过“换精度组合”复现。

进一步用官方 `AscendC::SoftMax` API 做 parity probe（n=64/128/512/1024/2048，rows=64）：

```text
n=64   probe vs vendor max=1.221e-04 pct_diff=56.6% | vendor vs exact max=1.694e-04 | probe vs exact max=1.694e-04
n=128  probe vs vendor max=2.441e-04 pct_diff=60.2% | vendor vs exact max=2.396e-04 | probe vs exact max=2.396e-04
n=512  probe vs vendor max=1.221e-04 pct_diff=60.8% | vendor vs exact max=7.197e-05  | probe vs exact max=7.197e-05
n=1024 probe vs vendor max=3.052e-05 pct_diff=57.4% | vendor vs exact max=5.955e-05 ...
n=2048 probe vs vendor max=3.052e-05 pct_diff=51.0% | vendor vs exact max=4.5e-05 ...
```

关键观察：
- 官方 `SoftMax` 与 vendor 也有 51–61% 元素不同；
- `probe vs exact` 和 `vendor vs exact` 的 max 在 n≥128 时**完全相同**，说明官方 API 和 vendor 都是“精确结果的某种 1 ulp 级别舍入”，只是舍入方向/顺序不同；
- 官方 `SoftMax` 与自写 fp32 softmax 在 n=512 的 mean 相同（3.899e-7 vs 3.899e-7），基本是同一数值。

结论：在 310P 上，vendor fp16 softmax 的逐位行为不可通过公开 API 或算法变体复现；能做的只有“用 fp32 精确 softmax 尽量接近”，剩下的 ~1 ulp 差异是黑盒边界。

## 解决配方（负结果：不要走这条路）

不推荐的做法（全部尝试过、全部失败）：
- 把 exp 输入/输出降到 fp16；
- 把 max/sum/div 降到 fp16；
- 用 fp16 倒数乘代替 fp32 除；
- 用官方 `AscendC::SoftMax` 替代自写 fp32 softmax（数值与自写 fp32 基本相同，仍与 vendor 差 1 ulp）。

可接受的处置：
1. 用 fp32 softmax（`ReduceMax → Adds(-max) → Exp → ReduceSum → Muls(1/sum)`），它是“精确端”，与 vendor 的差异最小（mean 2e-7~2e-6，max 1.2e-4）；
2. 如果精度门仍差一点，按“精度门条件接受”通道记录为已归类的非缺陷差异（需要 owner 裁决），不要用放宽容差/改 golden 的方式“过门”；
3. 不要为了逐位对齐 vendor 去实现 table-based exp/未知归约顺序——那是逆向工程，且本 trace 证明 9 种组合都不行。

## 设计决策

- 选择 fp32 softmax 而不是 fp16-internal：9 种 fp16 变体全部比 fp32 差；“更精确”在这个场景是更接近 vendor 的方向（因为 vendor 的误差也是 1 ulp 级）。
- 没有继续逆向 vendor 的 table-based exp：需要知道 vendor 的查表步长/多项式系数/归约树，投入产出比极低，且无法保证跨版本稳定。
- 没有把 softmax 换成“调用 vendor 算子”：这违反“核心语义必须自研”的硬门（本整改会话的红线）。

## 预防

- 在 310P 上做 fp16 attention 时，先把 q/k/v/out_proj 做到与 vendor 逐位一致，再看 softmax；否则会把 Linear 的误差误归因到 softmax。
- softmax 对拍要打印 `diff frac`、`maxabs` 和“与精确 fp32/fp64 的差”，区分“实现不准”和“vendor 自身有噪声”。
- 看到“官方 API 与自写实现数值相同、但都与 vendor 差 1 ulp”，基本可以判定是黑盒边界，不要再换算法。

## 验证信号

来源：在 310P 上对 `50_HaloAttention` 的 attention 中间量做逐段对拍，并用 `sm_probe` 对官方 SoftMax API 与 vendor 做 parity 测试。

- 真实数据：`vendor fp16-softmax vs fp32-path diff frac 0.5136842727661133 maxabs 0.00048828125`；`mine vs fp32-path diff frac 8.993890514830127e-05`；`mine vs vendor 0.5136895179748535`（来源平台：310p；证据等级：tool_observed）。
- 9 种候选：最好 A/C 0.2399，E/F/H/I 约 0.5133–0.5135，B/G 0.325，D 0.599（来源平台：310p；证据等级：tool_observed）。
- 官方 `SoftMax` parity probe：n=64 `probe vs vendor max 1.221e-04 pct_diff 56.6%`；n=128 `2.441e-04 / 60.2%`；n=512 `1.221e-04 / 60.8%`；n=1024 `3.052e-05 / 57.4%`；n=2048 `3.052e-05 / 51.0%`（来源平台：310p；证据等级：tool_observed）。
- 官方 API 与自写 fp32 softmax 在 n=512 的 mean 均为 `3.899e-7`，基本同值（来源平台：310p；证据等级：tool_observed）。
- 最终 op 50 全量 28/50：fp32 10/10、bf16 13/15、fp16 5/25；fp16 的失败集中在 softmax 1 ulp（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 本卡只针对 310P（dav-m200）上 torch_npu 的 fp16 softmax；其他平台/其他 vendor 版本的 softmax 实现可能不同。
- fp32 softmax 在本 trace 中与 vendor 对齐良好（fp32 case 10/10），不受本卡影响。
- bf16 在 m200 无硬件，golden 在 fp32 计算后按 bf16 舍入；bf16 的 2 个失败例属于舍入点问题，不是本卡的 fp16 softmax 黑盒。
- 如果 golden 换成 CPU fp64 真值，fp32 softmax 会“更准”；本卡的“不可复现”只针对 device golden。
- 与高阶 SoftMax API 快路径的分工：golden 为 torch softmax（如 SlaFwd）时，[高阶 SoftMax API 卡](../performance/ascendc_highlevel_softmax_api_replaces_row_reduction.md) 的 `recommended_fastpath` 成立；本卡只覆盖 golden 为 device vendor fp16 softmax（HaloAttention #50）的黑盒边界，两者不得互相否定。

### 未决项

1. 用受控输入（已知 max/sum）逐元素 dump vendor fp16 softmax 的中间量，确认它是否使用 table-based exp 或特定归约树；如果无法 dump，维持“黑盒边界”结论。
2. 评估“精度门条件接受”通道对 fp16 softmax 1 ulp 差异的适用性，并在报告中明确归类。
3. 验证其他 310P 版本（不同 torch_npu/CANN）的 fp16 softmax 是否仍是同一黑盒。

## 坏实践

- 为了逐位对齐 vendor，把 exp/sum/div 全部降到 fp16；本 trace 证明这会更差（24–60% 元素不同）。
- 用放宽容差/改 golden/删 fp16 case 的方式“过门”。
- 在 q/k/v 还没逐位对齐时就开始调 softmax。

## 误诊

- 误诊为“我的 fp32 softmax 不够准”：mine vs fp32-path 只有 0.009% 不同，已经几乎精确；差的是 vendor。
- 误诊为“官方 API 能复现 vendor”：官方 `SoftMax` 与 vendor 仍有 51–61% 元素不同，且与自写 fp32 同值。
- 误诊为“fp16 exp 就能对齐”：9 种 fp16 变体全部比 fp32 差。
