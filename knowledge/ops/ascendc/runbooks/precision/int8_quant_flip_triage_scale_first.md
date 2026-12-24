---
type: Runbook
title: int8 .5 翻转：先核对 scale 是否一致
description: int8 量化失配先按每行 scale 是否匹配分层：scale 大面积错是归约/回写 bug；scale 一致且 |Δ|=1 再看翻转点离
  .5 的距离判断是否最后一位。
tags:
- task.debugging
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-12T01:50:39Z'
platforms:
- 310b
---

# int8 .5 翻转：先核对 scale 是否一致

## 现象

11_DequantSwigluQuant 的输出是 `(q int8, scale fp32)`：动态量化按行求 `amax(|out|)`、`scale=amax/127`、`q=round(clamp(out/scale,-128,127))`。精度失败时，同一张报告里同时出现两类完全不同的失配：

- 类型 A：`scale` 只有 0.83~0.90 的行匹配（甚至 0.0），q 大面积错，最大失配远超 1；
- 类型 B：`scale` 逐行匹配（匹配率 1.0、最大绝对差 0.0），q 只有少量 ±1 的错，聚合匹配率 0.99 以上。

如果只看“q 有失配”就一起排查，会把归约/回写 bug 和最后一位舍入混在一起。

## 适用场景

- 工程形态：带每行动态 scale 的 int8 量化算子（SwiGLU/激活/反量化链）。
- API 路径：行 amax 归约（`WholeReduceMax`）+ scale 除法 + `round/clamp`；`scale` 同时作为输出张量。
- 已验证平台：310B（Ascend310B1）+ CANN 8.5.1。
- 粒度：整算子精度分诊（单用例级别）。
- 路线优先级：recommended_fastpath（先分层，再进入对应根因卡）。

## 根因

`scale` 与 `q` 共享同一个归约结果：`scale=amax/127`，`q=round(out/scale)`。因此 **`scale` 的比较结果是“归约与 scale 回写是否可信”的独立探针**：

- 若 `scale` 大面积错，问题一定在 `amax` 归约、scale 计算或 scale 写出路径，此时 q 的大面积错是下游放大，不是“浮点最后一位”。
- 若 `scale` 逐行匹配，归约与 scale 路径被排除；残余 ±1 只可能来自 `out`（或除法）的最后有效位差异。此时再看向量 `v=out/scale` 的翻转点离 `.5` 边界多远：距离在若干 ulp 以内 → 最后一位；距离远大于 ulp（例如 `|v|~10~90` 时 0.001~0.03，相当于 1e-4 相对量级）→ 说明 `out` 本身有系统性差异，应去查输入契约/列级广播参数，而不是归约。

## 解决配方

分诊步骤（可直接照做的探针）：

1. 逐例比较 `scale`：`torch.equal(ours_scale, golden_scale)` 与 `max_rel = max(|Δ|/|golden|)`；同时报告匹配行数比例。
2. 逐例统计 q：`mismatch = count(q!=gq)`、`max|Δ|`，并记录 `matched_ratio = 1-mismatch/numel`。
3. 对 `max|Δ|=1` 的用例，取失配元素在 golden 侧的 `v=out/scale`，计算 `dist=|frac(v)-0.5|` 的最小/中位/最大分布。
4. 打印失配元素的行列分布：是否集中在固定列、是否每行同列都翻。

判读：

```text
scale 大面积错              -> 归约 / scale 计算 / scale 回写 bug
scale 一致 + |Δ|=1
  + dist 在 ulp 量级       -> 浮点最后一位（exp/div/silu 舍入）
  + dist 远大于 ulp        -> out 系统性差异：查输入 dtype/契约、
                              列级广播参数（per-column scale/weight）
```

## 设计决策

- 把“scale 匹配率”作为第一分层键，而不是先看 q 的失配数；归约错误的放大效应会让 q 数字很大，掩盖真实层级。
- 把 `|frac(v)-0.5|` 分布纳入常规报告：它能把“±1”进一步分成“边界附近”和“整体偏移”。
- 0 误差计数保留为分析指标，但 pass 判据按 owner 裁决改为“±1 LSB 且 matched_ratio ≥ 0.99”（见失效边界，这不是修复）。

## 系统信息

- 平台：310B / Ascend310B1（dav-m300 / DAV_3002）。
- CANN：8.5.1；bisheng，C++17。
- 用例集：50 个契约用例 + 17 个边界/契约补充 + 确定性，共 69。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 分诊前（归约 bug 未修）：10 个用例 `scale` 失败，匹配率 0.0~0.983，最大绝对差可达 4.3e8；int8 聚合匹配率 0.9735。来源平台：310b；证据等级：tool_observed。
- 归约修复后：`scale` 失败用例数 0；一个 mode1 用例的 `scale` 与 golden 逐位相等（max_rel=0、ulp_max=0）。来源平台：310b；证据等级：tool_observed。
- 该 mode1 用例的 ±1 翻转集中在 25 个固定列、每行 24~25 个，翻转点距 `.5` 边界 min 3.8e-6、median 约 7e-3、max 约 0.031。来源平台：310b；证据等级：tool_observed。
- 最终全量：45,007,232 个 int8 元素，失配 121,428，匹配率 0.997302，max|Δ|=1；按 JSON 契约 dtype 复测 50 例全部满足 `matched≥0.99 且 |Δ|≤1`（最差 0.990045）。来源平台：310b；证据等级：tool_observed。

## 失效边界

- `scale` 的“匹配”用的是容差（`atol≈2^-16 + rtol`），不是逐位；一个在容差内的 scale 小误差仍可让整行 q 平移 1。分诊时最好同时报逐位与容差两个结果。
- “dist 远大于 ulp”只说明 `out` 有系统性差异，不能直接指向某个具体算子；需要继续用输入契约对照（dtype/广播）或逐列中间值 dump 缩小范围。
- 本 trace 最终按 owner 裁决把 int8 pass 判据从“0 误差”放宽为“±1 LSB 且 matched_ratio ≥ 0.99”。这是**验收边界裁决，不是修复配方**；残余翻转没有被消到 0，不能把该判据当成“已对齐”的证据。未决项：该 mode1 用例在生成器 fp32 输入下的系统性列差异没有追到指令级机制。
- 判据放宽后仍应保留 0 误差计数与失配分布，否则无法区分“ulp 级残余”和“新的回归”。

## 坏实践

- 把 q 失配数当成唯一指标，归约 bug 与最后一位舍入混排，导致先怀疑 exp 而不是先核对 scale。
- 在 scale 已逐位一致、翻转距离却远大于 ulp 时，继续在 exp/除法上打转，而不去核对输入契约与列级广播参数。
- 为凑 0 误差修改判据或删用例；本 trace 的判据变更是 owner 明确裁决并单独标注的验收边界，不属于工程修复。
- 不得把放宽后的判据（±1 LSB / matched≥0.99）当作通用修复或复用到其他 dtype；它只是本算子 owner 裁决的验收边界，主卡保留的是 scale-first 分诊逻辑。
