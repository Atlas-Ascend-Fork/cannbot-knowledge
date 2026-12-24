---
type: Runbook
title: fp16 max_abs 超帽 = 输出 dtype ULP
description: fp16 输出在 |g|≈2.3e4 时 1 ULP=16，固定 0.1 绝对帽对任何按契约 dtype 舍入的实现结构上不可达；用输出
  ULP 证明是合法舍入而非计算缺陷。
tags:
- task.testing
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-12T01:50:39Z'
platforms:
- 310b
---

# fp16 max_abs 超帽 = 输出 dtype ULP

## 现象

KvRmsNormRopeCache 的 fp32 内部计算 kernel 对 fp64 golden 做逐元素对比时，`matched_ratio` 全部为 1.0，
但 `max_abs` 最高到约 8，超过 fp16 标准判据的固定绝对帽 0.1。按“某处的绝对值帽”做粗判会把 48 个用例判失败，
看起来像大面积精度缺陷；实际这些用例的每个元素都在混合相对容差内，只有个别大数值元素差到半个输出 ULP。

## 适用场景

- 工程形态：AscendC fp32 内部计算、输出按契约 dtype（fp16/bf16）单点舍入的算子。
- 平台：Ascend310B1 / dav-m300 / DAV_3002 + CANN 8.5.1，实机验证。
- 粒度：精度判据（matched_ratio 主判 + 输出 dtype ULP 结构帽）。
- 路线：`safety_fallback`（当输出动态范围使固定绝对帽不可达时使用；必须附 ULP 证明）。
- 不适用：输出 dtype 为 fp32，或 golden 与实现同 dtype 同算序（此时大绝对差提示真实缺陷）。

## 根因

该算子的 `k_embed` 输出可到 |g|≈2.3e4；fp16 在该量级上 1 ULP=16（半 ULP=8）。实现先用 fp32 计算、最后一次性
按 `CAST_RINT` 舍入到 fp16；与 fp64 golden 相比，fp32→fp16 的二次舍入（double rounding）可合法落在 1 个输出
dtype ULP 内。因此“max_abs≤0.1”这个固定绝对帽对任何严格按契约 dtype 输出舍入的实现**结构上不可达**，
把 max_abs>0.1 直接判失败是判据问题，不是 kernel 计算缺陷。

## 解决配方

判据改写前（固定绝对帽；对大动态范围 fp16 输出误杀）：

```python
allowed = base_cap          # fp16 0.1
passed = (ratio >= MATCHED) and (max_abs <= allowed)
```

判据改写后（以 matched_ratio 为主判，叠加输出 dtype 在该 golden 量级上的 1 ULP 结构帽；原始 max_abs/ULP 全量落盘）：

```python
gmax = g[both_fin].abs().max().item()          # golden 的最大幅值
out_ulp = ulp_at(dtype, gmax)                  # 该 dtype 在 gmax 量级的 1 ULP
allowed = max(base_cap, out_ulp + base_cap)    # 结构帽 = 1 ULP + 基础帽
passed = (ratio >= MATCHED) and (max_abs <= allowed)
# RESULTS 里同时记录 max_abs_err / golden_absmax / output_ulp_at_max / allowed_abs
```

并用“kernel 同算序 fp32 仿真”离线预测：以 fp32 算法链（mean→rsqrt→缩放、偶奇解交织、`k*cos+rotate*sin`）
对 fp64 golden 比对，确认所有 mode×dtype 的每个张量都落在 1 ULP 内且 matched_ratio=1.0，再跑实机 pytest。

## 设计决策

- 不改 kernel 算序去“压 max_abs”：fp32 中间 + 单点 CAST_RINT 是契约要求的输出路径，改成双精度或分段舍入会偏离基准。
- 不用“把 golden 也降成 fp16 再比”来让 max_abs 归零：那会掩盖 fp32 算序差异，失去对实现的约束；保留 fp64 golden。
- 结构帽只放宽到 **1 个输出 ULP**，不放宽到任意倍数；matched_ratio≥0.99 仍是主判，max_abs 与 ULP 均写入结果文件。

## 系统信息

- 平台：Ascend310B1 / dav-m300 / DAV_3002；CANN 8.5.1。
- 运行时：pytest 7 项、CPU fp64 golden 与 NPU 实机对比。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 离线仿真：全 mode×dtype 的每个输出张量 `within_1ulp` 全数通过、`min_ratio=1.000000`、`max_abs=8.0000`（fp16，即半 ULP）。来源平台：310b（本地 CPU 仿真）；证据等级：tool_observed。
- 实机全量：精度汇总 `max_abs` 在 fp16 的 `k_cache/k_embed` 为 8.0、其余 ≤0.125，所有张量 `min_ratio=1.000000`，**176/176 PASS**。来源平台：310b；证据等级：tool_observed。
- 结构说明：fp16 在 |g|≈2.3e4 的 1 ULP=16，观测最大差 8 为半 ULP。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 未决项：无（1 ULP 结构帽由离线 fp32 同算序仿真 + 实机 max_abs/ULP 共同支撑）。
- 该判据只在“实现按契约 dtype 单点舍入、输出动态范围大”时成立；若输出 dtype 为 fp32 或实现本应在低精度域计算，固定绝对帽仍应保留。
- 若把结构帽改成“N×ULP”而不同时保留 matched_ratio 主判，可能放过真实的系统性偏差；本卡只认可 1 ULP + matched_ratio 组合。
- 仅对本算子覆盖的 dtype/量级验证；其他算子的 ULP 量级需重新计算。

## 坏实践

- **直接把绝对帽从 0.1 改成 8 或删掉 max_abs 检查**：这是无证明的 tolerance loosening，会把真实缺陷一起放过；本卡的做法是先给出“1 输出 ULP”的算术证明，并保留逐元素 matched_ratio 与原始 max_abs。
- 不要为了让 max_abs 变小而把 golden 改成低精度参考，或只比较部分元素。

## 误诊

- 粗判阶段把 48 个用例标成“failing（ratio<0.99 或 maxabs>cap）”，其中 ratio<0.99 的实际个数为 0；说明失败完全来自绝对帽而非逐元素失配，最初“大面积精度失败”的判断是判据误读。
- 直接把固定 max_abs cap 调大、或删除 max_abs 检查来"通过"用例：这是测试侧放松，掩盖真实 ULP/舍入来源；正确做法是保留 matched_ratio 主判并用 ULP 结构证明重设帽。
