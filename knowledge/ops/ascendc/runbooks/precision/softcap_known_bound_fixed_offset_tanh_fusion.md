---
type: Runbook
title: 固定 30 偏移替代 row-max + tanh 代数融合
description: softcap 的 logits 上界已知为 30，用常量 30 代替行最大值求 softmax，并把 tanh-1 融合为 -60/(e+1)，同时消掉
  row-max 归约与多条 tanh 向量 op。
tags:
- task.optimization
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T06:12:54Z'
platforms:
- 310b
---

# 固定 30 偏移替代 row-max + tanh 代数融合

## 现象
15_AttentionSoftmaxWithSoftcappingAndDropout 的参考实现是纯 PyTorch 链：

```
scaled = x / 30.0; clamped = tanh(scaled); softcapped = clamped * 30.0
out = softmax(softcapped, dim=-1, dtype=torch.float32).to(x.dtype)
```

朴素 AscendC 写法先物化 `tanh`（Mins/Maxs/Muls/Exp/Adds/Adds/Div 七条带 `PipeBarrier<PIPE_V>` 的链），再减行最大值、`Exp`、求和、逐元素除。在 310B 上逐行执行时，[1,16,128,128] fp16 的 wall-clock 随行数线性增长、由固定 op 开销主导，行数上万后完全被固定 op 开销主导；同时要额外做一次行最大值归约。

## 适用场景
- 算子形状：`softmax(tanh(x/c)*c)`（Gemma3 风格 softcapping），c 为正常数且 `tanh` 有界。
- 工程形态：AscendC MemBase kernel，行归约沿最后一维。
- 已验证平台：310B / dav-m300 / DAV_3002 + CANN 8.5.1。
- 粒度：整行 / 整 chunk fp32 向量。
- 路线优先级：`recommended_fastpath`——softcap 或任何“logits 上界已知”的 softmax 都可用固定偏移；不适用于上界未知或逐行动态上界的普通 softmax。
- 不适用：logits 无已知界、或必须严格复现行最大值语义的数值调试场景。

## 根因
softcapping 的输出 `c*tanh(x/c)` 严格落在 `[-c, c]`，因此 softmax 的平移量可直接取常量 `c`（此处 c=30）而无需逐行求最大值；又因 `tanh(t) = (e-1)/(e+1)`（`e=exp(2t)`），有 `c*(tanh(t)-1) = -2c/(e+1)`，于是 `z = -60/(e+1)` 直接在 `[-60, 0]` 内，`exp(z) ∈ [8.8e-27, 1]` 全为 fp32 正规数，既不溢出也不下溢。这样一次 `Div` 就替代了“物化 tanh + 减 1 + 乘 30 + 减 row-max”的四段链，同时省掉一次行归约。

## 解决配方
before（修改前的初版内核，逐行）：

```cpp
__aicore__ inline void TanhFp32(LocalTensor<float>& dst, LocalTensor<float>& src,
                                LocalTensor<float>& tmp, uint32_t calCount) {
    Mins(tmp, src, TANH_CLIP_MAX, calCount);   PipeBarrier<PIPE_V>();
    Maxs(tmp, tmp, TANH_CLIP_MIN, calCount);   PipeBarrier<PIPE_V>();
    Muls(tmp, tmp, TANH_DOUBLE_X, calCount);   PipeBarrier<PIPE_V>();
    Exp(tmp, tmp, calCount);                   PipeBarrier<PIPE_V>();
    Adds(dst, tmp, -1.0f, calCount);           PipeBarrier<PIPE_V>();
    Adds(tmp, tmp, 1.0f, calCount);            PipeBarrier<PIPE_V>();
    Div(dst, dst, tmp, calCount);              PipeBarrier<PIPE_V>();
}
// 调用侧
TanhFp32(rowbuf, rowbuf, work, cols_);
Adds(rowbuf, rowbuf, -1.0f, cols_);   // tanh - 1
Muls(rowbuf, rowbuf, CAP, cols_);     // *30
Exp(rowbuf, rowbuf, cols_);           // exp(z)
```

after（修改后的整 chunk 链，精确 Div 版）：

```cpp
// 整 chunk：in -> exp，无 tanh 物化、无 row-max
Muls(exp, in, INV_CAP, total);          // x/30（fp32；fp16/bf16 先整块 Cast）
Mins(work, exp, TANH_CLIP_MAX, total);
Maxs(work, work, TANH_CLIP_MIN, total);
Muls(work, work, TANH_DOUBLE_X, total); // 2t
Exp(work, work, total);                 // e = exp(2t)
Adds(work, work, 1.0f, total);          // e + 1
Div(exp, neg60, work, total);           // z = -60/(e+1)  （固定偏移已含在 -60 里）
Exp(exp, exp, total);                   // exp(z)
```

## 设计决策
- 常量偏移取 `c`（=30）而不是 0：softcapped 上界恰为 c，取 c 可保证 `z≤0`、`exp(z)≤1`，与 row-max 平移在数学上等价。
- 把 `c*(tanh-1)` 融合成 `-2c/(e+1)`：少物化一次 tanh，少一条 `Adds(-1)` 和一条 `Muls(*30)`。
- 仍保留 `clip(±8.8)`：`tanh` 在 |t|>8.8 后饱和，clip 对结果影响约 `e^-17.6≈2e-8`，可忽略，但让 `exp(2t)` 不溢出。
- 入口统一升 fp32、出口单点 CAST_RINT（OL-81 纪律）。

## 系统信息
- 平台：Ascend310B1（dav-m300 / DAV_3002）。
- 工具链：CANN 8.5.1，torch_npu 2.9.0，aarch64。
- 参考路线：纯 PyTorch 原生链 `div→tanh→mul→softmax(fp32)→cast`（同一 310B 平台）。
- 采集：msprof --quick Task_Duration + 自写 wall-clock timing probe。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 整 chunk 版本 prevalidate：fp32 `max_abs_err=2.682e-07` 且 `npu row sum=1.0`；fp16/bf16 与 CPU golden 逐位相同；`all -100` 行、`padded` 行全部匹配。来源平台：310b；证据等级：tool_observed。
- 全量 pytest：`85 passed`。来源平台：310b；证据等级：tool_observed。
- 相对收益：在同一 310B 平台、同一纯 PyTorch 参考链下，整 chunk 路线相对逐行路线在中/大 shape 上 Asc 耗时显著下降（例如 fp16 中等 shape 约降至 0.38 倍，大 shape 由落后转为领先）；这是同一算子两条实现路线的相对比较。来源平台：310b；证据等级：tool_observed。
- 固定偏移数值域：`z∈[-60,0]`、`exp(z)∈[8.8e-27,1]` 为推导值，并由 fp32 `max_abs~2.7e-7` 支撑。来源平台：310b；证据等级：tool_observed。

## 失效边界
- 只对“softcapped 值有已知统一上界 c”成立；普通 softmax 仍需 row-max 或分段上界。
- 若输入含 +Inf，`clip` 后 `e=exp(17.6)` 有限，`z→-60`，输出趋于行内均匀（与参考一致）；若输入含 NaN，则由 Mins/Maxs 的 NaN 语义传播（实测与参考一致）。
- fp16/bf16 的 tanh 在参考实现里按输入 dtype 计算，本实现统一升 fp32；差异落在混合容差内（实测逐位或 ≤4e-7），但未对极端 subnormal 输入逐一推导。
- 未决项：在 CANN 版本变化后复测 `exp` 在 [-60,0] 端点附近的实现差异。

## 坏实践
- 在 softcap 场景仍照抄“普通 softmax 先求 row-max”的模板，白付一次行归约和逐行事件链。
- 为了省一条 op 去掉 clip，导致 `exp(2t)` 在极端输入溢出。

## 误诊
（无）

