---
type: "Runbook"
title: head_dim 非 16 倍数要按 hdP 重排 head 块
description: 55 在 attn_dim=1278、hd=426 时只把 N 尾部补到 1280，但下游按 hdP=432 的 head 块索引；把权重/偏置散射到 hdP 块并统一用 innerF 后 case1 通过。
tags: [task.debugging, topic.precision, topic.data_movement.layout_transform, topic.attention]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# head_dim 非 16 倍数要按 hdP 重排 head 块

## 现象

`55_OutlookAttention` 的 case 1（fp16, `x=[2,8,15,1280]`, JSON kernel_size=3 → heads=3）输出几乎全错：

```text
case  1 FAIL matched=0.0003 maxabs=5.906e+00 MERE=8.961e+00 viol=289553
```

case 0（heads=2, C=448）能过，case 1 坏。算一下形状：
- `attn_dim = (C // heads) * heads = (1280 // 3) * 3 = 1278`（不是 16 的倍数）；
- `hd = 1278 / 3 = 426`（不是 8/16 的倍数）；
- host 把 N 补到 `innerP = round16(1278) = 1280`，`hdP = round16(426) = 432`，`innerF = heads*hdP = 1296`。

下游的 gather/fold/输出投影都按 `hdP` 的 head 块索引（head h 在列 `[h*hdP, h*hdP+hd)`），但 host 的权重只做了“尾部补零”：

```cpp
at::Tensor wvH = padRows(wv.to(at::kHalf), innerP);     // [innerP, c]
at::Tensor wpH = padCols(wp.to(at::kHalf), innerF);     // [c, innerF]
```

尾部补零会把 head 1 的数据放在列 `[426, 852)`，而下游按 `[432, 864)` 去读；heads≥1 的列全部错位。另外 gather kernel 的 `hd_ = c / heads = 1280/3 = 426`，`dp.blockLen = hd_*4/32 = 53.25` 被 uint16 截成 53，只拷 424 个 float，也不是 32B 对齐的行宽。

## 适用场景

- 工程形态：kernel 直调；多头 attention/卷积类算子，head_dim 不是 16（或 8）的倍数，需要 pad 到 `hdP`。
- API 路径：host 侧权重/偏置布局（`at::zeros` + `narrow.copy_`）、gather kernel 的 `DataCopy` 行宽、MatmulImpl 的 N。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0。
- 适用粒度：operator_family（多头结构 + head_dim 非对齐）。
- 路线优先级：recommended_fastpath。
- 明确不适用/未验证场景：head_dim 已经是 16 倍数时，`hdP==hd`，本卡的 scatter 退化为恒等；其他 head 布局（interleaved）未验证。

## 根因

存在两套列布局：
- **flat 布局**：`[head0 的 hd 列 | head1 的 hd 列 | ...]`，总宽 `inner = heads*hd`；
- **padded head-block 布局**：`[head0 的 hdP 列（后 hdP-hd 列补零）| head1 的 hdP 列 | ...]`，总宽 `innerF = heads*hdP`。

下游的 gather/fold/输出投影用的是 padded head-block 布局（head h 在 `h*hdP`）；host 的 `padRows/padCols` 只做“在末尾补零”，得到的是 flat 布局 + 尾部零。当 `hdP != hd` 时，两套布局从 head 1 开始就错位；`heads=2` 时 head 0 仍对，所以 case 0 能过，`heads=3` 时 head 1/2 错。

另外 `hd=426` 不是 8 的倍数，`DataCopy` 的 `blockLen = hd*4/32` 不是整数，uint16 截断后只拷贝 424 个 float，进一步破坏行宽；所以即使布局对了，也需要用 `hdP`（16 的倍数）作为每行宽度。

## 解决配方

before（尾部补零，flat 布局）：

```cpp
at::Tensor wvH = padRows(wv.to(at::kHalf), innerP);
at::Tensor waH = padRows(wa.to(at::kHalf), (heads * k2 * k2 + 15) / 16 * 16);
at::Tensor wpH = padCols(wp.to(at::kHalf), innerF);
at::Tensor bvF = bv.to(at::kFloat).contiguous();
...
at::Tensor vProj = at::empty({b * h * w, innerP}, x.options().dtype(at::kFloat));
launch_linear(xh, wvH, bvF, vProj, b * h * w, innerP, c);
...
int64_t cv = innerP, nhv = heads;
```

after（按 head 块散射到 hdP，统一用 innerF）：

```cpp
// head-block padded layout: head h occupies slots [h*hdP, h*hdP+hd).
// (a plain tail-pad is WRONG here: it would put head h's data at column
//  h*hd while every downstream stage indexes at h*hdP.)
at::Tensor wvH = at::zeros({innerF, c}, x.options().dtype(at::kHalf));
at::Tensor wpH = at::zeros({c, innerF}, x.options().dtype(at::kHalf));
at::Tensor bvF = at::zeros({innerF}, x.options().dtype(at::kFloat));
{
    at::Tensor wv16 = wv.to(at::kHalf);
    at::Tensor wp16 = wp.to(at::kHalf);
    at::Tensor bv32 = bv.to(at::kFloat);
    for (int64_t hh = 0; hh < heads; ++hh) {
        wvH.narrow(0, hh * hdP, hd).copy_(wv16.narrow(0, hh * hd, hd));
        wpH.narrow(1, hh * hdP, hd).copy_(wp16.narrow(1, hh * hd, hd));
        bvF.narrow(0, hh * hdP, hd).copy_(bv32.narrow(0, hh * hd, hd));
    }
}
at::Tensor waH = padRows(wa.to(at::kHalf), (heads * k2 * k2 + 15) / 16 * 16);
...
at::Tensor vProj = at::empty({b * h * w, innerF}, x.options().dtype(at::kFloat));
launch_linear(xh, wvH, bvF, vProj, b * h * w, innerF, c);
...
int64_t cv = innerF, nhv = heads;
```

gather 的调用改成 `cv = innerF`，kernel 内 `hd_ = c / heads = innerF/heads = hdP`（16 的倍数），`dp.blockLen = hdP*4/32` 是整数。

规则：
1. 只要 `hdP != hd`，所有“按 head 索引”的权重/偏置/输出都必须按 `[h*hdP, h*hdP+hd)` 散射，而不是尾部补零；
2. gather/fold 的行宽用 `hdP`，不是 `hd`；
3. 输出投影的 K 用 `innerF`，不是 `inner` 或 `innerP`；
4. `innerP` 只适合“无 head 结构或 hd 已 16 对齐”的中间张量；有 head 块时统一用 `innerF`。

## 设计决策

- 选择“散射到 hdP 块”而不是“让下游按 hd 索引”：下游的 fold/unfold/softmax 都按 `hdP` 的块做并行和掩码，改下游的索引会牵连多个 kernel；在 host 一次散射更局部。
- 选择 `at::zeros` + `narrow.copy_` 而不是 `padCols`：尾部 pad 无法表达“每个 head 后补 hdP-hd”的间隔；必须显式 memset + 逐 head copy。
- 保留 `waH` 的尾部 pad：`wa` 是每个 `(head, k2, k2)` 一个标量，按 `nLogit` 尾部 pad 是对的，不涉及 head 列布局。

## 预防

- host 侧出现 `innerP`/`innerF`/`hdP` 三个宽度时，先画一张 head 列布局图，确认每个张量用的是哪套；至少在一个注释里写明“下游按 hdP 索引”。
- 对 `hd` 不是 8/16 倍数的 case，先用最小 case（heads=2/3）验证 head 1 的列是否对；heads=1 会掩盖问题。
- gather 的 `blockLen` 用 `hdP`，并对 `hdP*sizeof(float) % 32 == 0` 加断言。

## 验证信号

来源：在 310P 上运行 `55_OutlookAttention` 的 `check55.py`（npubench-precision/v1 口径），对比 device golden。

- before：case 1 `FAIL matched=0.0003 maxabs=5.906e+00 MERE=8.961e+00 viol=289553`（来源平台：310p；证据等级：tool_observed）。
- after（head-pad 修复）：case 1 `PASS matched=0.9994 maxabs=1.953e-03 MERE=2.328e-05`，case 3 也通过（来源平台：310p；证据等级：tool_observed）。
- 与 pooled dtype 修复一起后：cases 0–4 `SUMMARY 5/5 PASS`，case 4（k=2）`matched=1.0000 maxabs=7.812e-03 MERE=4.058e-07`（来源平台：310p；证据等级：tool_observed）。
- 全量最终 47/50，剩余失败为 case 42 的间歇 race/cap（与 head-pad 无关）（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 本卡针对 `attn_dim = (C//heads)*heads` 且 `hdP != hd` 的布局；如果 `hd` 已经 16 对齐，散射是恒等，不需要本卡。
- 如果下游改成 flat 布局（按 `inner` 索引），本卡的散射逻辑需要相应回退；两套布局不能混用。
- 未验证 `head_dim` 为 0/1 或 heads 不整除 C 的边界（本 trace 的 attn_dim 是向下取整到 heads 的倍数）。

### 未决项

1. 给 host 加一个布局自检：`vProj`/`folded` 的列宽、`wvH/wpH` 的 head 块偏移、gather 的 `cv/hd` 必须一致。
2. 验证 `hdP` 不是 16 倍数（例如 8 的倍数）时 gather 的 32B 对齐是否仍成立；本卡的 hdP 是 round16。
3. 检查其他多头算子（50/54/57）是否有同型的 head 块布局问题。
- 同算子不同根因：另见 [ol_softmax_logits_row_pitch_bias](ol_softmax_logits_row_pitch_bias.md)、[multibatch_scratch_row_pitch](multibatch_scratch_row_pitch.md)。三张卡分别是 head 块 hdP 散射、ol_softmax 行距+bias、per-batch scratch 行距，必须分别修复，勿合并成聚合卡，也勿互相套用配方。

## 坏实践

- 用 `padRows/padCols` 做“尾部补零”来处理 head_dim 非 16 倍数。
- 只测 heads=1 或 hd 已对齐的 case，忽略 head 1 的列错位。
- gather 的 blockLen 直接用 `hd`，不检查 32B 对齐。

## 误诊

- 误诊为“GEMM 的 N 不是 16 倍数”：N 已经补到 1280/1296，问题在 head 块布局。
- 误诊为“Fold/Gather 的索引错”：gather 的源 stride 是对的（1280），错的是 host 权重没有按 hdP 散射。
- 误诊为“fp16 精度地板”：case 1 的误差是 5.9（信号量级），不是 1 ulp。
