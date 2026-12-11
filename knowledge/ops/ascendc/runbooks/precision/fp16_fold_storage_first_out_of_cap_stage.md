---
type: "Runbook"
title: "fp16 fold 存储是 fp32 边际组的首个越界 stage"
description: "逐 stage 对比 candidate 与同进程 golden：vProj/logits/attn/oPatch 全 viol=0，folded 的 half 舍入首个越界（maxabs 0.03），再传到 out。"
tags: [task.debugging, topic.precision, topic.compute.quantization, topic.implementation.api_layer.high_level_api]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: ["310p"]
---

# fp16 fold 存储是 fp32 边际组的首个越界 stage

## 现象

在 55_OutlookAttention 的 310P（dav-m200，CANN 9.0.0）上，交付候选的 fp32 边际组（本 trace 中编号 28/42/43 的用例）长期有 1–787 个元素越过 strict comparator 的 cap（atol 1e-3 + rtol 2^-13·|cand|），maxabs 1e-3–3e-3。为定位“到底是哪一个 stage 引入的”，写了一个 stage localizer：在同一进程、同一权重下，用 golden 的 torch 链计算每个中间 stage，再与 candidate 的调试 clone 逐 stage 比较（half 存储的 stage 与 `fp16(golden_stage)` 比）。

case42 的结果：

```
  vProj    matched=0.99979 maxabs=1.907e-06 MERE=3.604e-07 viol=0
  logits   matched=0.99981 maxabs=1.907e-06 MERE=5.191e-07 viol=0
  attn     matched=0.99994 maxabs=0.0001221 MERE=4.144e-08 viol=0
  oPatch   matched=0.99962 maxabs=0.0009384 MERE=4.847e-07 viol=0
  folded   matched=0.99964 maxabs=0.03125 MERE=7.409e-07 viol=873
  out      matched=0.99056 maxabs=0.002354 MERE=1.959e-05 viol=638
```

case43 同型：

```
  vProj    matched=0.99981 maxabs=9.537e-07 viol=0
  logits   matched=0.99980 maxabs=9.537e-07 viol=0
  attn     matched=0.99994 maxabs=0.0001221 viol=0
  oPatch   matched=0.99959 maxabs=0.0004873 viol=0
  folded   matched=0.99962 maxabs=0.01562 MERE=7.695e-07 viol=495
  （out 行在该次读取中只保留到 folded 的逐元素样例，未完整捕获）
```

即：3 个 Linear、softmax、bmm 的输出都在 cap 内（vProj/logits 只有 ~2e-6 的 fp32 噪声），首个越界 stage 是 **folded（fold 的 fp16 存储）**：maxabs 恰为 half 在数值 10–30 附近的 ULP（0.0156/0.03125），viol 数百。它的误差再经最后一次投影放大/传播，形成 out 的数百 viol。

## 适用场景

- 工程形态：kernel 直调 / 自研多 stage 算子与 torch golden 的逐 stage 精度定位。
- API 路径：调试 clone（host 在每 stage 后 clone 输出）+ torch golden 链（`F.linear`/`F.unfold`/`F.avg_pool2d`/`F.softmax`/`F.fold`）。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`same_operator`（本算子的 fp32 边际链路；方法可迁移到任何多 stage 算子）。
- 路线优先级：`recommended_fastpath`（先做 stage 级定位，再决定是否改存储/舍入）。
- 明确不适用/未验证：没有 stage clone 的交付 build 不能直接做该定位；其它算子需自行实现 golden stage 链。

## 判别方法

1. 在 candidate 的 host 里用环境变量 gate 掉每 stage 的 clone（本 trace 用 `OL55_DEBUG`），保存 `pooled/logits/attn/vProj/oPatch/folded`。
2. 用同一份权重在 device 上按冻结 forward 的语义重建 golden stage（注意 `unfold` 的 padding/stride 位置参数、head 布局、pool 的 fallback）。
3. 对 fp32 stage 直接比较；对 half 存储的 stage，与 `golden_stage.to(torch.float16).float()` 比较（否则会把 0.5 ULP 的存储舍入误判为算术误差）。
4. 用 npubench 的 strict cap 语义（matched_ratio、viol、MERE）算每个 stage 的越界数；第一个 viol>0 的 stage 就是根因入口。

## 观测与解释

- vProj/logits 的 maxabs ~1.9e-6 说明两个 Linear 与 vendor 的 fp32-internal 语义基本一致（操作数 RN-fp16 + fp32 累加；见 [RN-fp16 卡](310p_fp32_matmul_fp16_internal_bare_mmad_bit_exact.md)），差异来自 fp32 累加顺序。
- attn 的 maxabs 1.22e-4 就是 half 在 1 附近的 ULP，且是与 `fp16(golden attn)` 比较后的值，说明 softmax 的 fp32 输出只在极少数元素上翻转了半 ULP（约 0.006%）。
- oPatch maxabs 4.9e-4–9.4e-4，来自 attn 的 1-ULP 差异经 bmm 放大（K 很小，放大有限）。
- folded 的 maxabs 恰好是 half ULP：fold 的 fp32 累加结果与 golden 的 fp32 fold 相差 ~1e-4–1e-3，在数值 10–30 处跨过半 ULP 边界，cast 到 half 后翻转 1 ULP；这些翻转就是 folded 的 viol。
- out 的 viol 是 folded 的半 ULP 翻转经最终 Linear（K 较大）传播后的结果。

## 预防

- 在 fp32 边际 case 上，先做 stage localizer；不要一上来就怀疑最后一个 Linear 或整个链路。
- 比较 half 存储的 stage 时，必须与 `fp16(golden)` 比，而不是与 fp32 golden 比；否则会把正常的存储舍入当成误差。
- 如果第一个越界 stage 是 half 存储，先评估“改 fp32 存储”是否真的能改变最终输出（本 trace 的答案是否定的，见 [fold fp32 负结果卡](fold_fp32_storage_rne_output_neutral.md)），再决定是否投入。

## 验证信号

以下信号来自 55_OutlookAttention 在 310P/device 5 上的 stage localizer（fp32 边际 case42/43，同一进程同一权重；candidate 带 OL55_DEBUG stage clone）。

- case42 的 vProj/logits/attn/oPatch 四个 stage 均 `viol=0`（vProj maxabs 1.907e-06），folded 首个越界 `viol=873 maxabs 0.03125`，out `viol=638 maxabs 0.002354`（来源平台：310p；证据等级：tool_observed）。
- case43 同型：前四个 stage `viol=0`，folded `viol=495 maxabs 0.01562`；该次日志的 out 行未完整捕获，但同一构建的 check55 仍失败（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 Ascend310P3 + CANN 9.0.0、本算子的 fp32 边际 case 上验证；其它算子的“首个越界 stage”可能不同。
- stage localizer 依赖 golden 链的参数绑定正确（本 trace 曾因 `F.unfold` 的 dilation/padding 位置参数与 fold 输入通道数写错而得到错误结论，修正后才得到上述数据）。
- 未决项：folded 的 fp32 golden 与 candidate 的 fp32 fold 的直接对比未做（candidate 只存 half）；若要进一步定位 fold 累加顺序，需要在 fold kernel 里临时输出 fp32。

## 坏实践

- 拿 candidate 的 half stage 与 fp32 golden 直接比，看到 1e-3 级差异就判定“fold 算错了”；实际是存储舍入。
- 在 stage 定位前就改最后一个 Linear 的 tiling/K 序；本 trace 表明 vProj/logits 已经是 viol=0，改它们没有意义。
- golden 链用位置参数写 `F.unfold(x, k, p, s)` 时把 dilation/padding 弄反；会得到完全不同的 L 和错误的 stage 对比。
