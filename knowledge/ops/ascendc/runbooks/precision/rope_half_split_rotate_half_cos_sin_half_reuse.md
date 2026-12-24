---
type: Runbook
title: RoPE 半剖 rotate_half 与 cos/sin 半区重复
description: 参考 RoPE 用半剖 rotate_half（-x2|x1）而不是偶奇交错旋转，且 emb = cat([freqs, freqs])
  使两半 cos/sin 逐位相等，因此 kernel 只算半区 cos/sin 并在两半复用。
tags:
- task.debugging
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-14T07:04:05Z'
platforms:
- 310b
---

# RoPE 半剖 rotate_half 与 cos/sin 半区重复

## 现象

RoPE 最容易写错的两点在本算子上同时出现，且都不会抛错、只会让输出“看起来接近但不一致”：

1. **旋转是半剖而不是交错**。参考实现 `rotate_half(x) = cat([-x2, x1])`，其中 `x1` 是前一半通道、`x2` 是后一半通道。很多 RoPE 实现是偶奇交错（even/odd），两者对同一输入给出不同结果。
2. **cos/sin 是半区重复的**。参考先算 `freqs = position_ids * inv_freq`（长度 = 头维的一半），再 `emb = cat([freqs, freqs], -1)` 把两半拼成整头维，然后取 cos/sin。于是整头维的 cos/sin 前半与后半**完全相同**。

实现时曾用一个 slice 偏移去验证“两半 cos 是否逐位相等”，第一次结论是 `False`，一度怀疑假设不成立；核查发现是比对时用的是元素个数 `4` 而不是半长 `5`（切片错位），按正确半长重比后结论为 `True`。

## 适用场景

- 工程形态：任何 RoPE / 旋转位置编码算子，尤其需要与 PyTorch 参考链逐位对齐时。
- API 路径：AscendC 向量半宽切片（`LocalTensor[off]` 取半段做 Mul/Sub/Add）。
- 验证平台：Ascend310B1 / dav-m300 / DAV_3002，CANN 8.5.1。
- 粒度：RoPE 段（cos/sin 计算 + rotate_half）。
- 路线优先级：`recommended_fastpath`（半剖公式 + 半区 cos/sin 复用）；`banned`（交错式 even/odd 旋转）。

## 根因

参考的 `rotate_half` 是“半剖交换取负”（`out_lo = x_lo*cos - x_hi*sin`，`out_hi = x_hi*cos + x_lo*sin`），而 `emb = cat([freqs, freqs])` 保证两半 cos/sin 逐位相同。因此 kernel 只需为半头维计算一次 cos/sin，就能同时服务两半；把旋转写成交错式或为后一半另算 cos/sin 都会偏离参考语义。

## 解决配方

改前（交错式 even/odd 旋转，与参考不一致）：

```cpp
// 错误直觉：out[2i] = x[2i]*cos[i] - x[2i+1]*sin[i]; ...
```

改后（半剖公式；cos/sin 只算半区，两半复用）：

```cpp
// ComputeCosSin：只为半头维计算 cos/sin
uint32_t n = t * HALF_;
M300CosFp32(cf, freq, x0, rnd, kpi, n);
M300SinFp32(sf, freq, x0, rnd, kpi, n);

// NormRopeTile：半剖 rotate_half
// out_lo = e*cos - o*sin
Mul(s1, ft[rr * D_],          cf[rr * HALF_], HALF_);
Mul(s2, ft[rr * D_ + HALF_],  sf[rr * HALF_], HALF_);
Sub(s1, s1, s2, HALF_);
Cast(out[rr * D_], s1, RoundMode::CAST_RINT, HALF_);
// out_hi = o*cos + e*sin
Mul(s3, ft[rr * D_ + HALF_],  cf[rr * HALF_], HALF_);
Mul(s4, ft[rr * D_],          sf[rr * HALF_], HALF_);
Add(s3, s3, s4, HALF_);
Cast(out[rr * D_ + HALF_], s3, RoundMode::CAST_RINT, HALF_);
```

## 设计决策

- 只算半区 cos/sin：省一半超越函数工作量，且与 `emb` 的半区重复语义完全一致。
- 用半剖公式而不是交错：直接照抄参考的 `rotate_half` 语义，避免“看起来对”的近似。
- 验证“两半相等”时严格用半长偏移切片；这类断言一旦切片错位就会给出假阴性。

## 系统信息

- SoC：Ascend310B1（dav-m300 / DAV_3002）
- CANN：8.5.1；工程形态：torch-extension raw-launch
- 相关 kernel 段：`ComputeCosSin`、`NormRopeTile`

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 半区重复性探针：按正确半长比对，`cos dup exact: True`、`sin dup exact: True`（首次用错偏移得到 `False`，修正后半长后为 `True`）—— 来源平台：310b；证据等级：tool_observed。
- 全量精度 `PRECISION_TOTAL=255 PASS=255 FAIL=0`（58/58 JSON + 补充用例），含位置编码为 0 的边界用例（cos=1, sin=0）—— 来源平台：310b；证据等级：tool_observed。

## 失效边界

- 仅适用于 `emb = cat([freqs, freqs])` 这种半区重复的参考语义；若参考改成交错式 even/odd，本配方不适用。
- 半剖公式要求头维为偶数且 `HALF_ = D/2`；奇数头维未验证。
- 未决项：未对“交错式”错误实现做量化对照，只从语义上排除。

## 坏实践

- 凭“RoPE 就是偶奇交错”的惯性直接写 even/odd，不与参考核对 `rotate_half` 的具体形式。
- 验证“两半相等”时切片偏移用任意元素数而非严格半长，得到假阴性后误判假设不成立。

## 误诊

- 首次探针 `half dup exact: False` 被一度当成“cos/sin 两半确实不相等”，实际是比对切片用错长度导致的测量错误；重新按半长比对即得 `True`。

