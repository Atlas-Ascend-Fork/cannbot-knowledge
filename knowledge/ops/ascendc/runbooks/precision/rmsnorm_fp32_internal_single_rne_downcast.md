---
type: Runbook
title: RMSNorm fp32 累加 + 单点 RNE 降转
description: FusedAddRmsnorm 在 310B 上把加/平方/ReduceSum/Sqrt/Div 全部放在 fp32，只在最后做一次 CAST_RINT
  降转，并分母用真实 H；内部计算避免低精度域累加漂移，输出残差来自最终舍入与 fp32 链归约顺序差异、受容差约束（小 shape bf16 逐位一致，大 shape max_abs 随规模增大但 matched_ratio=1.0 且处于容差内），全量 79/79 通过。
tags:
- task.implementation
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T02:06:00Z'
platforms:
- 310b
---

# RMSNorm fp32 累加 + 单点 RNE 降转

## 现象

18_FusedAddRmsnorm 的 ref 是纯 PyTorch 原生链：

```
x = hidden.float() + residual.float()
inv = rsqrt(mean(x^2, -1) + eps)
y = (x * inv) * weight.float()
y.to(hidden.dtype)
```

输入 dtype 覆盖 fp32/fp16/bf16（50 例）。若在 fp16/bf16 域里累加平方和，多行大 H 时会出现可见漂移；本实现把内部计算全部放在 fp32，只在写出时做一次 RNE 降转，最终全量 `79/79 PASS`，误差主要受最终舍入与 fp32 链顺序差异影响（小 shape 上 bf16 逐位一致，大 shape 的最大绝对误差仍落在 bf16 容差内）。

## 适用场景

- 平台：310B（Ascend310B1 / DAV_3002 / dav-m300），CANN 8.5.1。
- 算子形态：row-wise RMSNorm / FusedAddRmsnorm（行级归约 + 逐元素融合），fp16/bf16 输入、输出与输入同 dtype（内部 fp32）。
- API 路径：`Cast(CAST_NONE)` 升 fp32、`Mul`+`ReduceSum`（Level-2 count 形式）、`Div`/`Sqrt` 求 rsqrt、`Mul/Muls` 逐元素、`Cast(CAST_RINT)` 单点降转。
- 路线优先级：`recommended_fastpath`。
- 不适用：fp32-only 算子（无需升/降转）；对 rsqrt 的 ULP 有更严要求的场景（本实现用 Sqrt+Div 匹配 ref 顺序，而非 Reciprocal intrinsic）；输入/中间值含 NaN/Inf 或超出输出 dtype 可表示范围（需 IEEE 特殊值语义，见失效边界）。

## 根因

bf16/fp16 尾数短，若在低精度域累加平方和，误差随 H 增大而累积；本实现把 `sum(x^2)`、`mean=sum/cols_real`、`+eps`、`1/sqrt(mean+eps)` 全部在 fp32 完成，且乘法顺序严格沿用 ref 的 `(x*inv)*w`，最后只做一次 `CAST_RINT`（round-to-nearest-even）降转。内部 fp32 计算避免了低精度域累加漂移；相对 fp64 golden 的输出残差来自最终 `CAST_RINT(RNE)` 舍入与 fp32 链归约顺序差异，受容差约束（小 shape bf16 逐位一致，大 shape `max_abs` 随规模增大但 `matched_ratio=1.0` 且处于容差内，见验证信号/失效边界）；分母使用真实 H（而非 padding 后的 cols），padding 列以 0 参与平方和因此不影响结果。用 `Sqrt` 再 `Div(1,·)` 而不是 `Reciprocal` intrinsic，是为了贴合 ref 的 `rsqrt` 数值顺序。

## 解决配方

实现（fp32 内部 + 单点降转）：

```cpp
// pass 1：升 fp32 后相加（fp32 输入直接 Add）
if constexpr (sizeof(T) == 4) {
    Add(xrow[off], h_l, r_l, cur);
} else {
    Cast(xrow[off], h_l, RoundMode::CAST_NONE, cur);
    Cast(work,       r_l, RoundMode::CAST_NONE, cur);
    Add(xrow[off], xrow[off], work, cur);
}

// 归约：sum(x^2) -> mean -> +eps -> sqrt -> 1/·
Mul(sqrow, xrow, xrow, cols_);
ReduceSum(red, sqrow, sh, static_cast<int32_t>(cols_));
Duplicate(hh, cols_real_f_, FAR_LANE);
Div(ms, red, hh, FAR_LANE);          // mean = sum / 真实 H
Adds(ms, ms, eps_, FAR_LANE);
Sqrt(ms, ms, FAR_LANE);
Duplicate(one, 1.0f, FAR_LANE);
Div(rs, one, ms, FAR_LANE);          // rstd

// pass 2：按 ref 顺序 (x*inv)*w，然后单点 RNE 降转
Muls(xrow[off], xrow[off], rstd, cur);
Cast(work, w_l, RoundMode::CAST_NONE, cur);
Mul(xrow[off], xrow[off], work, cur);
Cast(y_l, xrow[off], RoundMode::CAST_RINT, cur);
```

## 设计决策

- 单一升精度点（`CAST_NONE`）与单一降精度点（`CAST_RINT`）：中间不再做任何 fp16/bf16 往返。
- 乘法顺序 `(x*inv)*w` 与 ref 一致，避免 `x*(inv*w)` 带来的舍入顺序差异。
- mean 的分母用 host 传入的真实 H（float），与 padding 宽度解耦。
- eps 以 fp32 标量传入（JSON 的 1e-5~1e-8 可表示），不参与低精度运算。

## 系统信息

- 平台：Ascend310B1（dav-m300 / DAV_3002），单设备 npu:0；CANN 8.5.1。
- 运行时：torch 2.9.0+cpu / torch_npu 2.9.0。
- golden：CPU fp64 参考链 → 输出 dtype 单点 RNE；判定用混合容差 + 双门限（fp32 2^-10/2^-16/1e-2，fp16 2^-9/2^-9/1e-1，bf16 2^-6/2^-6/1e-0，matched≥0.99）。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 全量精度 `79 passed, 0 failed`（50 JSON + 15 边界 + 8 subnormal + 3 非对齐 + 3 确定性），全部 matched_ratio=1.000000；确定性 3 dtype × 3 次逐位一致。来源平台：310b；证据等级：tool_observed。
- 修复扫描中 bf16 小 shape 的最大绝对误差为 0（逐位一致），大 shape 的最大绝对误差随规模增长但仍处于 bf16 容差内（大 shape bf16 `max_abs` 0.5/0.25、fp16 0.0625，均 `matched_ratio=1.0`）。来源平台：310b；证据等级：tool_observed。
- subnormal Part C 全部 candidate 非零数与 golden 一致（无 FTZ），说明升 fp32 的路径不损失次正规。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 不是与 fp64 golden 逐位一致：bf16/fp16 误差随行规模增大而增加，受最终 `CAST_RINT(RNE)` 舍入与 fp32 链归约顺序差异约束，但仍在容差内。
- 输入/中间值为有限值域且不超出输出 dtype 可表示范围：310B / dav-m300 / CANN 8.5.1 的 `Cast(CAST_RINT)` 为饱和转换（NaN→0、±Inf/溢出→±dtype max），与 torch IEEE 语义不同（见 [`dav_m300_cast_rint_saturating_ieee_fixup.md`](dav_m300_cast_rint_saturating_ieee_fixup.md)）；本卡 79/79 用例输入均为有限值；本 trace 的 +Inf 观测为 fp16/bf16 golden NaN 64 vs actual 0（非判定门槛，与 errata 卡一致）。若需 NaN/Inf/溢出的 IEEE 语义，须按该卡在 fp32 域用 Compare/Select 修正。
- `Sqrt`+`Div` 比 `Reciprocal` intrinsic 多一条向量指令，数值更贴近 ref 但性能略差；未做两者的精度/性能对照实验。
- 仅 310B + CANN 8.5.1；`ReduceSum` 的实现分支随 CANN 版本变化时需复核。
- 未覆盖 HiFLOAT32/fp8 等其他 dtype。

## 坏实践

- 在 bf16/fp16 域做平方和累加或在中间多次降转，导致多行大 H 的漂移。
- 用 `x*(inv*w)` 之类改变乘法结合顺序，制造与 ref 的舍入差异。
- 把 padding 宽度当作均值分母，导致非对齐 H 时 mean 偏小。

## 误诊

- 无。

