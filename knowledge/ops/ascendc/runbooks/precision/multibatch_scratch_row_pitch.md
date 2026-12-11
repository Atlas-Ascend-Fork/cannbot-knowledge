---
type: "Runbook"
title: 多 batch scratch 行距错配致 B≥2 全错
description: 100 的 scratch 用全局 max 尺寸分配，但 kernel 按 per-batch 的 skP 当行距，导致 B≥2 的行重叠/NaN；改成每个 batch 按实际 [sqP,skP] 分配后 B≥2 例通过。
tags: [task.debugging, topic.precision, topic.memory, topic.data_movement.layout_transform]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# 多 batch scratch 行距错配致 B≥2 全错

## 现象

`100_BlockSparseAttnBwd` 的单 batch case（B=1）逐一通过后，跑全量发现一批 B≥2 的 case 输出 NaN/巨大误差：

```text
case 0 (B=1) PASS
case 3 (B=2) FAIL dq(mr=0.8505,max=8.60e+01) dk(mr=0.5343,max=nan) dv(mr=1.0000,max=0.00e+00)
case 5 (B=2) FAIL dq(mr=0.7116,max=7.12e+02) dk(mr=0.8224,max=7.48e+04) dv(mr=0.9991,max=nan)
case 8 (B=2) FAIL dq(mr=0.7820,max=nan) dk(mr=0.5553,max=nan) dv(mr=1.0000,max=0.00e+00)
case 10 / 13 (B=2) 同类
```

规律：**所有失败 case 都是 B≥2**；B=1 的 case 0/1/2/4/6/7/9/11/12 通过。

## 适用场景

- 工程形态：kernel 直调；一个算子内有 batch 维，scratch（scores/dP/P/dS）按 batch 复用。
- API 路径：host 的 `at::zeros({sqPmax, skPmax})` scratch + kernel 的 `DataCopy`/GEMM 行偏移；多 batch 循环。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0。
- 适用粒度：operator_family（多 batch + per-batch 变长序列）。
- 路线优先级：recommended_fastpath。
- 明确不适用/未验证场景：所有 batch 的 sq/sk 完全相同（则 max 尺寸等于实际尺寸）时不触发。

## 根因

host 为了复用内存，在 batch 循环外分配了一套“按全局最大 shape”的 scratch：

```cpp
const int64_t sqPmax = round16(maxSQ), skPmax = round16(maxSK);
at::Tensor sScr = at::zeros({sqPmax, skPmax}, kF32);
at::Tensor dpScr = at::zeros({sqPmax, skPmax}, kF32);
at::Tensor pScr = at::zeros({sqPmax, skPmax}, kF16);
at::Tensor dsScr = at::zeros({sqPmax, skPmax}, kF16);
at::Tensor deltaScr = at::zeros({round16(maxSQ)}, kF32);
at::Tensor dvTile = at::zeros({skPmax, D}, kF32);
at::Tensor dqTile = at::zeros({sqPmax, D}, kF32);
at::Tensor dkTile = at::zeros({skPmax, D}, kF32);
```

但 kernel 内部按 **per-batch 的 `sqP/skP`** 作为行距（GEMM 的 N=skP、pds 的 `t*skP`、store 的 `r*...`）。当 batch b 的 `skP < skPmax` 时：
- GEMM 写 C 按 `[sqP, skP]` 连续写，但 buffer 的行距是 `skPmax` → 行与行重叠；
- pds 读 `sGM_[t*skP_]`，而 sScr 的实际行距是 `skPmax` → 读到上一行/下一行的数据；
- 最终表现为 NaN/巨大误差，且只在 B≥2 且各 batch 的 sk 不等时出现。

## 解决配方

before（全局 max 尺寸、batch 间复用）：

```cpp
const int64_t sqPmax = round16(maxSQ), skPmax = round16(maxSK);
at::Tensor sScr = at::zeros({sqPmax, skPmax}, kF32);
...
for (int64_t b = 0; b < B; ++b) {
    const int64_t sqP = round16(sq), skP = round16(sk);
    for (int64_t h = 0; h < H; ++h) {
        ... // kernel 用 sqP/skP 做行距
    }
}
```

after（每个 batch 按实际 shape 分配；scratch 只在该 batch 内复用）：

```cpp
for (int64_t b = 0; b < B; ++b) {
    const int64_t sqP = round16(sq), skP = round16(sk);
    // scratch sized exactly for this batch: the GEMM row stride IS skP, so a
    // shared max-sized buffer would break rows (seen as multi-batch garbage).
    at::Tensor sScr = at::zeros({sqP, skP}, kF32);
    at::Tensor dpScr = at::zeros({sqP, skP}, kF32);
    at::Tensor pScr = at::zeros({sqP, skP}, kF16);
    at::Tensor dsScr = at::zeros({sqP, skP}, kF16);
    at::Tensor deltaScr = at::zeros({round16(sq)}, kF32);
    at::Tensor dqTile = at::zeros({sqP, D}, kF32);
    at::Tensor dkTile = at::zeros({skP, D}, kF32);
    at::Tensor dvTile = at::zeros({skP, D}, kF32);
    for (int64_t h = 0; h < H; ++h) {
        ... // 同一 batch 内仍复用；kernel 的 sqP/skP 与 buffer 行距一致
    }
}
```

规则：
1. scratch 的行距必须等于 kernel 使用的 per-batch 行距；要么每 batch 按实际 shape 分配，要么所有 kernel 统一用全局 `skPmax` 做行距（后者要多 padding/掩码，不推荐）；
2. 跨 batch 复用时，不能把“全局 max 尺寸的 buffer”与“per-batch 行距”混用；
3. 分配放在 batch 循环内、head 循环外；B≤4 时分配开销可接受。

## 设计决策

- 选择“每 batch 重新分配”而不是“统一用 skPmax 行距”：统一 max 行距会让所有 kernel 的索引都改成 `skPmax`，牵连面大，而且小 batch 的 GEMM 会写很多 padding；每 batch 分配只改 host，风险最小。
- 选择在 batch 循环内、head 循环外分配：同一 batch 的多个 head 可以复用同一套 scratch；不同 batch 不共享。
- 保留 `deltaScr` 的 `round16(sq)`：delta 是 per-row 标量，行距是 1，不涉及 skP。

## 预防

- host 里出现 `sqPmax/skPmax` 与 `sqP/skP` 两套尺寸时，检查每个 kernel 的行距用的是哪一套；不能混。
- 多 batch 的 case 要单独测，不要只测 B=1；B=1 会掩盖行距不一致。
- 在 host 加断言：`scratch.size(0) == sqP && scratch.size(1) == skP`（对 per-batch 分配的版本）。

## 验证信号

来源：在 310P 上运行 `100_BlockSparseAttnBwd` 的 `prec_run.py` 全量/分段。

- before：case 3/5/8/10/13（均 B=2）失败，出现 `max=nan` / `max=8.60e+01` 等；B=1 的 case 0/1/2/4/6/7/9/11/12 通过（来源平台：310p；证据等级：tool_observed）。
- after：分段运行 `done 7 pass 6`（case 0–6，fails 仅 case 6）、`done 17 pass 12`（fails 6/7 等），B≥2 的 case 3/5/8/10/13 不再出现在失败集合；全量推进到 32/50（来源平台：310p；证据等级：tool_observed）。
- 最终 32/50 的失败集合为 [6,7,8,12,15,17,20,22,23,24,30,34,36,39,42,43,44,45]，已不含 3/5/10/13（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 本卡针对“scratch 全局 max 尺寸 + kernel per-batch 行距”的错配；如果所有 batch 的 sq/sk 相同，max 尺寸等于实际尺寸，不会触发。
- 每 batch 分配会增加 host 分配次数（B≤4 可接受）；如果 B 很大，需要改成预分配多块或统一行距。
- 未验证 `sqP/skP` 不是 16 倍数时的 GEMM/pds 行距；本 trace 的 round16 保证了对齐。

### 未决项

1. 在 host 加自检：每个 batch 的 scratch 尺寸与传给 kernel 的 `sqP/skP` 完全一致。
2. 验证 B 很大（>8）时的分配开销与内存峰值，必要时改成 per-batch 视图 + 统一 max 行距。
3. 检查其他多 batch 算子（50/55/57）是否有同型的 max-size scratch 复用。
- 同算子不同根因：另见 [head_dim_non16_pad_scatter](head_dim_non16_pad_scatter.md)、[ol_softmax_logits_row_pitch_bias](ol_softmax_logits_row_pitch_bias.md)。三张卡分别是 head 块 hdP 散射、ol_softmax 行距+bias、per-batch scratch 行距，必须分别修复，勿合并成聚合卡，也勿互相套用配方。

## 坏实践

- 用全局 max shape 分配 scratch，却让 kernel 按 per-batch shape 做行距。
- 只测 B=1 就认为多 batch 没问题。
- 把 B≥2 的 NaN 归因于 mask/streaming 逻辑，而不先检查 scratch 行距。

## 误诊

- 误诊为“mask 分支错”：B=1 的 blocksparse/streaming head 也有 mask，但通过；失败与 B≥2 强相关。
- 误诊为“GEMM 的 K 对齐错”：K 与 batch 无关，B=1 已通过。
- 误诊为“NaN 来自上游输入”：同一输入 B=1 正常，B=2 才 NaN，指向跨 batch 的 buffer 复用。
