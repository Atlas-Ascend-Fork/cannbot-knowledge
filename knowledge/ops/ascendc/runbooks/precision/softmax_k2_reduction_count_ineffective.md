---
type: "Runbook"
title: "softmax 按 k2 lane 归约不复现 torch 归约树"
description: "k2 与 k2p(补零) 的 sum 在 ~36% 行差 1 ULP，但把 AscendC ReduceSum 的 count 改成 k2 后 attn 的 1-ULP 差不变，下游 viol 未改善。"
tags: [task.debugging, topic.precision, topic.compute.reduction, topic.implementation.api_layer.high_level_api]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: ["310p"]
---

# softmax 按 k2 lane 归约不复现 torch 归约树

## 现象

在 55_OutlookAttention 的 310P（dav-m200，CANN 9.0.0）上，fp32 边际组的 stage localizer 显示 `attn` 相对 `fp16(golden attn)` 有约 0.006% 的元素差 1 个 half ULP（maxabs 1.22e-4）。自研 softmax 的末步已确认与 vendor 一致（reciprocal-multiply），剩下的可疑点是 `ReduceSum` 的归约树：vendor softmax 对 `k2` 个元素求和，而自研 kernel 对 `k2p = round_up(k2,16)` 个 lane 求和（实值之外补零）。

先做探针验证“补零会不会改变 fp32 求和结果”：对随机 [N,k2] 的 exp 值，比较

```python
s9 = e.sum(-1)                                       # k2 lanes
sp = torch.cat([e, zeros(N, k2p-k2)], dim=-1).sum(-1)  # k2p lanes（补零）
```

输出：

```
k2 9  k2p 16 sum9-vs-padded ndiff 2967 / 8192 max 4.768e-07
k2 81 k2p 96 sum9-vs-padded ndiff 5085 / 8192 max 9.537e-07
k2 1  k2p 16 sum9-vs-padded ndiff 0 / 8192 max 0.0
k2 49 k2p 64 sum9-vs-padded ndiff 4952 / 8192 max 9.537e-07
```

即在 k2=9/81/49 时，补零到 16/96/64 的求和与按 k2 求和有 36%–62% 的行差 1 ULP（k2=1 无差）。这支持“归约树不同”的假设。

于是做 cycle 1：把 softmax kernel 的

```cpp
ReduceSum(red_, sU_, red_[64], static_cast<int32_t>(k2p_));
```

改成

```cpp
ReduceSum(red_, sU_, red_[64], static_cast<int32_t>(k2_));
```

并在注释里写明理由。构建后重跑 stage localizer：

```
  attn     matched=0.99994 maxabs=0.0001221 viol=0     ← 与改前相同
  oPatch   matched=0.99959 maxabs=0.001242 viol=0
  folded   ... viol=0（该构建同时带 fold-fp32）
  out      viol=1207（该 draw）
```

attn 的 1-ULP 差完全没有变化（maxabs 仍是 1.22e-4），oPatch/out 也没有改善。结论：AscendC 的 `ReduceSum(count=k2)` 并没有复现 torch softmax 的归约树（或差异来自 exp 等其它中间步骤），这条杠杆无效。

## 适用场景

- 工程形态：kernel 直调 / 自研 softmax 与 torch softmax 逐位对齐。
- API 路径：AscendC `ReduceSum(dst, src, work, count)`；torch `sum/softmax` 的 last-dim reduction。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`same_operator`（本算子的 softmax；归约树结论可参考，但需重测）。
- 路线优先级：`banned`（把“改 ReduceSum 的 count 为 k2”当成消除 attn 1-ULP 差的手段）。
- 明确不适用/未验证：k2=1 时无差异（本 trace 已验证）；其它 count/形状未验证。

## 根因

torch softmax 在 NPU 上的归约实现与 AscendC `ReduceSum` 不是同一个树（或至少在 count=k2 时仍不同）。即使把 padding 的零去掉，硬件/库的 partial-sum 分组顺序仍可能与 torch 的 kernel 不同；fp32 加法不结合，1 ULP 差异就会保留。另有可能是 exp 的实现差异（本 trace 未隔离），因此“count=k2 无效”不能单独证明归约树是唯一来源。

## 尝试实现

```cpp
// op_kernel/outlook_attention.cpp（cycle 2）
// ReduceSum consumes sU_ on the same V pipe (in-order); the
// extra V_S here only costs a pipeline drain per row.
// Sum over exactly k2 lanes: the vendor softmax reduces k2
// lanes, and a k2p-lane tree with zero padding rounds
// differently (measured ~36% of rows differ by 1 ULP), which
// flips single fp16 ULPs downstream.
ReduceSum(red_, sU_, red_[64], static_cast<int32_t>(k2_));
```

（改前同一位置为 `ReduceSum(red_, sU_, red_[64], static_cast<int32_t>(k2p_));`）

## 预防

- 在改归约 count 之前，先用探针确认“补零求和确实与按 k2 求和不同”，再确认“AscendC 的 count=k2 与 torch 的 k2 求和相同”；本 trace 只验证了前者，后者是否成立由 stage 结果否定。
- 把 softmax 的每个中间步骤（scale、max、subtract、exp、sum、reciprocal）都做独立逐位对比；只对齐末步或 count 不足以消除 1 ULP。
- 在 fp32 边际 case 上，任何 softmax 改动都要用 stage localizer 看 `attn` 的 maxabs 是否真的下降，而不是只看 out 的 viol 数（draw 波动会误导）。

## 验证信号

以下信号来自 55_OutlookAttention 在 310P/device 5 上的 sum-padding 探针与 k2-count 构建：探针比较 k2/k2p 求和，构建后 stage localizer 比较 attn 与 fp16(golden)。

- 探针：k2=9/81/49 时 `sum9-vs-padded` 的 ndiff 为 2967/5085/4952（共 8192 行），max 4.77e-7–9.54e-7；k2=1 时 ndiff=0（来源平台：310p；证据等级：tool_observed）。
- 改 count=k2 后，attn 相对 fp16(golden) 仍是 `maxabs=0.0001221 viol=0`，与改前相同；oPatch/out 无改善（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 Ascend310P3 + CANN 9.0.0、本算子的 k2 形状上验证；其它平台/形状的归约树可能不同。
- 该负结果不排除“exp 实现差异”或“torch softmax 的其它中间步骤”是 attn 1-ULP 差的来源；本卡只否定“把 ReduceSum count 改成 k2”这一条杠杆。
- 未决项（优先）：逐元素对比 AscendC `Exp` 与 torch exp 的输出；在 NPU 上确认 torch softmax 的实际归约树（是否分块、块大小、是否与硬件 ReduceSum 一致）。

## 坏实践

- 看到“补零求和与按 k2 求和不同”就直接改 count，而不先验证 AscendC 的 count=k2 是否与 torch 的 k2 求和一致。
- 用 out 的 viol 数判断 softmax 改动是否有效；不同进程的权重 draw 会让 out 的 viol 数波动数百，必须看 attn stage 的逐位差异。
