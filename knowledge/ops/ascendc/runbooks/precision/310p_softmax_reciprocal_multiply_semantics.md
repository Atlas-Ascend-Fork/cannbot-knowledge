---
type: "Runbook"
title: "310P softmax 用倒数乘而非除法"
description: "310P 上 torch.softmax 与 exp(z-max)*(1/sum) 逐位相同（diff=0），与 e/s 有 1 ULP 级差异；自研 softmax 必须用 reciprocal-multiply 对齐。"
tags: [task.debugging, topic.precision, topic.compute.elementwise.math_function, topic.implementation.api_layer.high_level_api]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-07T03:06:41Z'
platforms: ["310p"]
---

# 310P softmax 用倒数乘而非除法

## 现象

在 55_OutlookAttention 的 310P（dav-m200，CANN 9.0.0）上做 fp32 边际精度诊断时，agent 需要判断参考实现 `F.softmax` 的最后一步是“除以 sum”还是“乘 sum 的倒数”。两者数学等价，但 fp32 舍入不同：除法与“先算 1/s 再乘”在最后一位上会分叉，经过后续 fp16 cast 可能翻转半 ULP。

在 device 上用同一组随机 fp32 logits 对比三条链：

```python
g = torch.softmax(z, dim=-1)          # vendor softmax
mx = z.max(-1, keepdim=True).values
e = torch.exp(z - mx)
s = e.sum(-1, keepdim=True)
A = e / s                             # divide
B = e * (1.0 / s)                     # reciprocal-multiply
```

四组形状/scale 的输出：

```
shape (4096, 9) scale 1.0  div diff 7947 2.98e-08  recip diff 0 0.0
shape (4096,16) scale 1.0  div diff 14904 2.98e-08 recip diff 0 0.0
shape (4096, 9) scale 9.0  div diff 8646 1.49e-08  recip diff 0 0.0
shape (8192,81) scale 1.0  div diff 167244 2.98e-08 recip diff 0 0.0
```

即 vendor softmax 与 `exp(z-max)*(1/sum)` **逐位相同**（recip diff=0），与 `e/s` 在 1e-8 量级有大量 1 ULP 差异。自研 `ol_softmax` 本来就是 `Muls(inv)`（倒数乘），这一点与 vendor 对齐；诊断时不应把它列为怀疑对象。

## 适用场景

- 工程形态：kernel 直调 / 自研 softmax 与 torch_npu `softmax` 做逐位对齐。
- API 路径：`torch.softmax`；AscendC `ReduceMax`/`Adds`/`Exp`/`ReduceSum`/`Muls`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0 + torch_npu。
- 适用粒度：`platform_wide`（310P 上 torch softmax 的末步语义）。
- 路线优先级：`recommended_fastpath`（对齐参考时用 reciprocal-multiply，而不是 divide）。
- 明确不适用/未验证：其它平台/框架实现；softmax 的 exp/ReduceMax/ReduceSum 中间步骤是否也逐位一致需单独验证。

## 判别方法

1. 在 device 上取与参考同形状的随机 fp32 logits。
2. 分别按 `e/s` 与 `e*(1/s)` 构造两条链，与 `torch.softmax` 逐位比较。
3. 若 `recip diff=0` 而 `div diff>0`，则参考实现使用倒数乘；自研 kernel 应保持 `Muls(inv)`。
4. 注意：本探针的 `mx`、`e`、`s` 都来自 torch 自己的 max/exp/sum，所以它只证明“末步是倒数乘 + torch 的归约/exp 语义”，不证明 AscendC 的 `Exp`/`ReduceSum` 与 torch 逐位一致。

## 探针与观测

```python
import torch
import torch_npu
torch.npu.set_device("npu:0")
dev = "npu:0"
torch.manual_seed(7)
for shape, scale in [((4096, 9), 1.0), ((4096, 16), 1.0), ((4096, 9), 9.0), ((8192, 81), 1.0)]:
    z = (torch.randn(shape, device=dev) * 3.0)
    if scale != 1.0:
        z = z / scale
    g = torch.softmax(z, dim=-1)
    mx = z.max(-1, keepdim=True).values
    e = torch.exp(z - mx)
    s = e.sum(-1, keepdim=True)
    A = e / s
    B = e * (1.0 / s)
    dA = (g != A).sum().item(); dB = (g != B).sum().item()
    mA = (g - A).abs().max().item(); mB = (g - B).abs().max().item()
    print("shape", shape, "scale", scale, "div diff", dA, mA, "recip diff", dB, mB)
```

原始输出：

```
shape (4096, 9) scale 1.0 div diff 7947 2.9802322387695312e-08 recip diff 0 0.0
shape (4096, 16) scale 1.0 div diff 14904 2.9802322387695312e-08 recip diff 0 0.0
shape (4096, 9) scale 9.0 div diff 8646 1.4901161193847656e-08 recip diff 0 0.0
shape (8192, 81) scale 1.0 div diff 167244 2.9802322387695312e-08 recip diff 0 0.0
```

## 预防

- 自研 softmax 的末步保持 `Muls(x, 1/s)`，不要改成 `Div`；如果从别的实现迁移，先跑这个三行探针。
- 对齐 softmax 的残余 1 ULP 差异时，先排除“末步 divide vs reciprocal”，再查 exp/ReduceSum 的归约树。
- 本探针不能替代“与参考 softmax 的整段逐位比较”；末步一致不代表中间步骤一致。

## 验证信号

以下信号来自 55_OutlookAttention 在 310P/device 5 上的 softmax 算术探针：同一组 logits 对比 vendor softmax、divide 与 reciprocal-multiply 三条链。

- 四组形状/scale 下 `recip diff 0 0.0`（逐位相同），`div diff` 7947–167244、max 1.5e-8–3.0e-8（来源平台：310p；证据等级：tool_observed）。
- 自研 `ol_softmax` 的末步是 `Muls(sU_, sU_, inv)`（倒数乘），与该结论一致（来源平台：310p；证据等级：artifact_verified，源码事实）。

增量（57_ParallelPolarizedSelfAttention，310P）：
- 倒数原语 probe：basic `Reciprocal` vs torch `max 4.773e-03 mean 5.797e-04 relmax 2.82e-03`（来源平台：310p；证据等级：tool_observed）。
- 倒数修复 before：`kernel out vs ref MERE=6.782e-04 matched=0.1113 max=1.997e-02`（来源平台：310p；证据等级：tool_observed）。
- 倒数修复 after：`kernel out vs ref MERE=5.220e-05 matched=0.9089 max=1.677e-03`；`torch-from-dbg vs ref MERE=5.221e-05 matched=0.9090`；`combine-only max=2.384e-05 mean=2.315e-06 MERE=7.473e-07`（`matched=0.9089` 为贴 0.9 门的刚好过线值）（来源平台：310p；证据等级：tool_observed）。
- 官方 checker cases 0–3：`0 PASS matched=0.9830 maxabs=7.812e-03 MERE=2.839e-04 viol=0`、`1 PASS 0.9797/7.812e-03/2.954e-04`、`2 PASS 0.9682/1.309e-03/4.379e-05`、`3 PASS 0.9945/7.812e-03/2.361e-04`，`SUMMARY 4/4 PASS`（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 Ascend310P3 + CANN 9.0.0 + torch_npu 上验证；其它平台可能使用 divide。
- 该结论只覆盖 softmax 的末步；本 trace 后续把 `ReduceSum` 从 k2p lane 改为 k2 lane 并没有消除 attn 的 1 ULP 差异，说明归约树/其它中间步骤才是残余来源（见 [softmax k2 归约负结果卡](softmax_k2_reduction_count_ineffective.md)）。
- 倒数 Newton 细化只针对 fp32 sigmoid/LayerNorm；fp16 输入的 Reciprocal 误差与传播未验证。
- Newton 的 `d` 必须大于 0（sigmoid 的 `1+exp(-x)` 恒 >0）；`d` 接近 0 时 `r0` 可能溢出，需要另行处理。
- after 的 `matched=0.9089` 贴 0.9 门，属刚好过线；不要把它写成“大裕量”或据此放宽其它 case 的门。
- 倒数原语精度与 softmax 末步倒数乘是两条独立结论：本节不主张“所有 softmax 必须用倒数乘”。
- 未决项：AscendC 的 `Exp` 与 torch 的 exp 是否逐位一致；torch softmax 的 ReduceSum 归约树与 AscendC `ReduceSum` 的对应关系。

## 增量：basic Reciprocal 是 vrec 快速近似，sigmoid/LayerNorm 需一次 Newton 细化

### 现象

整改 `57_ParallelPolarizedSelfAttention` 时，LayerNorm + sigmoid 分支的输出与 golden 差距很大，但逐段看 chz/conv 都已对齐：

```text
kernel out vs ref: MERE=6.782e-04 matched=0.1113 max=1.997e-02
torch-from-dbg vs ref: MERE=3.601e-04 matched=0.2267 max=1.024e-02
```

`kernel out` 与 `torch-from-dbg`（用 host 的 torch 复算同一批中间量）都差，说明不是 kernel 的某个 tiling/搬运问题，而是**数值原语**在 sigmoid 里引入了系统误差。sigmoid 的实现是：

```cpp
Muls(tU_, tU_, -1.0f, cp_);
Exp(tU_, tU_, cp_);
Adds(tU_, tU_, 1.0f, cp_);
Reciprocal(tU_, tU_, cp_);   // 1/(1+exp(-x))
```

### 根因

dav-m200 的 basic `Reciprocal` 是快速近似（vrec 指令），不是精确的 1/x。用 4096 个 `[0.5,4]` 的输入与 `torch.reciprocal` 对比：

```text
basic Recip  vs torch: max=4.773e-03 mean=5.797e-04 pct=100.0% relmax=2.82e-03
```

相对误差最大 2.82e-3、均值 5.8e-4。sigmoid 的 `1/(1+exp(-x))` 直接用它，误差会传播到 LayerNorm 后的通道权重（chw）和最终输出；在本 trace 的 fp32 case 上表现为 MERE 6.8e-4、matched 0.11。

Newton 迭代一次可把相对误差从 `ε` 降到约 `ε²`：`r1 = r0*(2 - d*r0)`。以 `ε=2.8e-3` 计，`ε² ≈ 7.8e-6`，足以回到 fp32 门的 1.22e-4 以内。

### 解决配方

before（直接 Reciprocal）：

```cpp
// sigmoid
Muls(tU_, tU_, -1.0f, static_cast<int32_t>(cp_));
Exp(tU_, tU_, static_cast<int32_t>(cp_));
Adds(tU_, tU_, 1.0f, static_cast<int32_t>(cp_));
PipeBarrier<PIPE_ALL>;
Reciprocal(tU_, tU_, static_cast<int32_t>(cp_));
PipeBarrier<PIPE_ALL>;
```

after（一次 Newton 细化）：

```cpp
// sigmoid -- vrec on dav-m200 is only ~2e-3 accurate, so refine it
Muls(tU_, tU_, -1.0f, static_cast<int32_t>(cp_));
Exp(tU_, tU_, static_cast<int32_t>(cp_));
Adds(tU_, tU_, 1.0f, static_cast<int32_t>(cp_));
PipeBarrier<PIPE_ALL>;
Reciprocal(wU_, tU_, static_cast<int32_t>(cp_));          // r0 ~ 1/d
Mul(bU_, wU_, tU_, static_cast<int32_t>(cp_));            // d*r0
Muls(bU_, bU_, -1.0f, static_cast<int32_t>(cp_));
Adds(bU_, bU_, 2.0f, static_cast<int32_t>(cp_));          // 2 - d*r0
Mul(tU_, wU_, bU_, static_cast<int32_t>(cp_));            // r1 = r0*(2-d*r0)
PipeBarrier<PIPE_ALL>;
```

第二个 sigmoid（独立的 `PpaSigmoid` kernel）同样处理：

```cpp
Muls(xU_, xU_, -1.0f, cnt);
Exp(xU_, xU_, cnt);
Adds(xU_, xU_, 1.0f, cnt);
PipeBarrier<PIPE_ALL>;
Reciprocal(tU_, xU_, cnt);                 // vrec is ~2e-3 accurate on m200
Mul(xU_, tU_, xU_, cnt);                   // d*r0
Muls(xU_, xU_, -1.0f, cnt);
Adds(xU_, xU_, 2.0f, cnt);                 // 2 - d*r0
Mul(xU_, tU_, xU_, cnt);                   // r0*(2-d*r0)
PipeBarrier<PIPE_ALL>;
```

要点：

- 需要一个临时 buffer 存 `r0`（LN 里复用 `wU_`，独立 sigmoid 里新增 `tU_`）；
- 一次 Newton 足够；如果对精度要求更高，可迭代两次，但会增加向量指令；
- 也可以用 `Div(dst, 1.0, d)` 真除，但本 trace 的 kernel 路径统一用 Newton，避免真除的性能/精度差异。

### 设计决策

- 选择 Newton 细化而不是改 `Div`：在 m200 上 `Reciprocal` 是单指令，Newton 只多 4 条向量指令；`Div` 的吞吐/延迟未知且可能更慢。
- 选择一次 Newton：`ε² ≈ 8e-6` 已远小于 fp32 门 1.22e-4；两次 Newton 的收益不足以抵消开销。
- 复用已有 buffer（LN 的 `wU_`/`bU_` 在 affine 后已死）而不是新增 UB 缓冲：节省 UB。

### 预防

- 在 310P 上用 `Reciprocal` 前先问“这里能不能容忍 0.2–0.3% 的相对误差”；sigmoid/归一化通常不能，需要 Newton 或真除。
- 看到 sigmoid/LayerNorm 的输出系统性偏 0.2–0.3%，先查 `Reciprocal` 是否未细化。
- 把 Newton 细化封装成 `ReciprocalRefined(dst, src, tmp, n)`，避免每个算子各写一遍。

### 修复效果与边界（勿写成大裕量）

- 修复后 `kernel out vs ref MERE=5.220e-05 matched=0.9089 max=1.677e-03`；`torch-from-dbg vs ref MERE=5.221e-05 matched=0.9090`。**`matched=0.9089` 是贴着 0.9 门的刚好过线值，不是大裕量**；不要把该修复表述为“余量充足”。
- 官方 checker cases 0–3 为 `4/4 PASS`（`matched 0.9830/0.9797/0.9682/0.9945`），那是另一口径的检查，不能替代对 `matched=0.9089` 贴门的如实描述。
- 本节讲的是**倒数原语的精度**（vrec 近似 + Newton 细化），不是“softmax 必须用倒数乘”。本卡主线（310P vendor softmax 末步用倒数乘对齐）与本节是两条独立的结论：倒数精度 ≠ softmax 末步语义；不要把 Newton 细化结论外推成所有 softmax 都必须改写成倒数乘。
- 与 310P 数学原语实测表的 reciprocal 行一致（见 [310P 数学原语数值对齐实测表](dav_m200_math_primitive_accuracy_route.md)）。

## 坏实践

- 把“softmax 末步用除法还是倒数乘”当成无关紧要的实现细节；在逐 ULP 对齐的评测里，这会稳定产生大量 1 ULP 差异。
- 在 softmax 已用倒数乘的情况下继续优化这一末步，而把 `ReduceSum` 的归约树放在一边；本 trace 的实测表明后者才是残余来源。
