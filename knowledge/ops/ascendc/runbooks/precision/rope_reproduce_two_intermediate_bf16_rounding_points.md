---
type: Runbook
title: RoPE/qk-norm 两处中间 bf16 舍入点必须复现
description: 参考在两处中间量上降回输入 dtype——fp32 算完的 cos/sin、以及进入 RoPE 前的 RMS 归一化结果；
  全程 fp32 的 kernel 会与 golden 相差约一个 bf16 ULP，因此这两次 CAST_RINT 往返属于契约的一部分。
tags:
- task.debugging
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T06:12:54Z'
platforms:
- 310b
---

# RoPE/qk-norm 两处中间 bf16 舍入点必须复现

## 现象

按“数学上等价”的思路把整个链写成一个纯 fp32 的 AscendC kernel（fp32 累加、fp32 三角函数、只在最后输出转回 bf16），与 golden 比对时 q/k 输出出现系统性偏差：逐元素最大绝对误差达到约一个 bf16 ULP（本 trace 量化为 0.03125），且偏差不是随机噪声而是集中在经过 RoPE 的元素上。参考实现里有两次“提前降精度”：

- `cos = emb.cos().to(query.dtype)` / `sin = emb.sin().to(query.dtype)`（fp32 算完 cos/sin 后立刻降成 bf16 存储）；
- `rms_norm(...)` 返回 `(weight_f32 * x_normed).to(x.dtype)`（归一化结果在进入 RoPE 前先降成 bf16）。

kernel 若省掉这两次舍入、全程 fp32 计算，最终结果与 golden 的最大绝对差即上面量化的 0.03125。

## 适用场景

- 工程形态：任何复现“fp32 计算 + 指定中间点降 dtype”的 PyTorch 参考链（RMSNorm、LayerNorm、RoPE、cos/sin 预计算）。
- API 路径：AscendC `Cast` 的 `CAST_RINT`（round-to-nearest-even）→ `CAST_NONE`（dtype 提升）往返。
- 验证平台：Ascend310B1 / dav-m300 / DAV_3002，CANN 8.5.1。
- 粒度：kernel 内每个“参考实现里出现 `.to(dtype)` 的位置”。
- 路线优先级：`recommended_fastpath`（在每个中间舍入点做 CAST_RINT→CAST_NONE 往返）。

## 根因

参考语义不是“纯 fp32 后一次舍入”，而是“在 cos/sin 与 RMSNorm 输出处各做一次 bf16 存储舍入，再继续用 bf16 精度的值参与后续乘加”。这是 bf16 的低精度工作区间，省掉一次中间舍入会让后续乘加吃到不同量级的误差，最终与 golden 相差约一个 bf16 ULP。要让 kernel 逐位对齐，必须在同样的中间点做同样的 round-to-nearest-even 舍入。

## 解决配方

改前（全程 fp32，只在最后转 bf16；与 golden 差约一个 bf16 ULP）：

```cpp
// cos/sin 保持 fp32；RMS norm 结果保持 fp32；RoPE 全程 fp32；仅末端 Cast 到 T
Cast(out, s1, RoundMode::CAST_RINT, HALF_);
```

改后（在两个参考舍入点各做一次 bf16 往返）：

```cpp
// ComputeCosSin: fp32 sin/cos -> bf16 存储舍入 -> 提升回 fp32 参与 RoPE
Cast(cb, cf, RoundMode::CAST_RINT, n);   // cos -> bf16
Cast(sb, sf, RoundMode::CAST_RINT, n);   // sin -> bf16
Cast(cf, cb, RoundMode::CAST_NONE, n);   // 提升回 fp32
Cast(sf, sb, RoundMode::CAST_NONE, n);

// NormRopeTile: RMS 归一化结果先 bf16 舍入，再参与 RoPE
Muls(ft[rr * D_], ft[rr * D_], r, D_);
Mul(ft[rr * D_], ft[rr * D_], wf, D_);
Cast(nrm, ft[rr * D_], RoundMode::CAST_RINT, D_);   // -> bf16
Cast(ft[rr * D_], nrm, RoundMode::CAST_NONE, D_);   // -> fp32
// 随后再做 rotate_half / rope
```

## 设计决策

- 用 CAST_RINT（round-to-nearest-even）而不是截断：与 torch 的 `.to(bfloat16)` 舍入模式一致。
- 只在参考实现真正出现 `.to(dtype)` 的两处插入舍入；其余中间量保持 fp32，避免过度降精度。
- 把“纯 fp32 直算 vs 两处中间 bf16”的差异做成 informational 指标（不计入 pass 判据），用来量化这两处舍入的必要性。

## 系统信息

- SoC：Ascend310B1（dav-m300 / DAV_3002）
- CANN：8.5.1；工程形态：torch-extension raw-launch
- 相关 kernel 段：`ComputeCosSin`、`NormRopeTile`

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 全量精度 `PRECISION_TOTAL=255 PASS=255 FAIL=0`（58/58 JSON + 补充用例），q/k 输出 max_abs 落在 bf16 容差内 —— 来源平台：310b；证据等级：tool_observed。
- informational 量化：纯 fp32 直算链 vs 参考的两处中间 bf16 舍入，q、k 的 max_abs 均为 0.03125（约一个 bf16 ULP，远小于 bf16 atol+rtol 判据）—— 来源平台：310b；证据等级：tool_observed。

## 失效边界

- 仅覆盖 bf16 输入的舍入；fp16 路径的舍入点与 ULP 不同，本 trace 未单独量化。
- 若上游参考实现不包含中间 `.to(dtype)`（纯 fp32 golden），则不应插入这两处舍入。
- 未决项：未逐元素统计这两处舍入对最终结果的符号偏差分布，只给了最大绝对差量级。

## 坏实践

- 用“放宽容差 / 改判据”掩盖纯 fp32 直算与 golden 的差距——差距来自语义舍入点，不是容差问题。
- 在 RoPE 前对 RMS 输出做截断（CAST_FLOOR/CAST_TRUNC）而不是 round-to-nearest——与 torch 舍入模式不一致。

