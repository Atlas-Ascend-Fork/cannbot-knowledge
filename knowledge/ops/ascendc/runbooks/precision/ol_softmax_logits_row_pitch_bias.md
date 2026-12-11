---
type: "Runbook"
title: logits 行距错位 + bias 尾越界导致 NaN
description: 55 的 ol_softmax 用 heads*k² 作 logits 行距，而 host 按 nLogit=16 分配；同时 bias 只分配 heads*k² 个却被 GEMM 按 N=16 读，尾部垃圾/NaN 进入结果。
tags: [task.debugging, topic.precision, topic.data_movement.layout_transform, topic.memory]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# logits 行距错位 + bias 尾越界导致 NaN

## 现象

`55_OutlookAttention` 的 case 2（fp32, `x=[8,57,25,64]`, heads=2, k=1, p=0, s=1, L=1425）输出量级失控：

```text
case  2 FAIL matched=0.7869 MERE=2.119e-01 maxabs=1.390e+05 viol=154624
```

`k2=1` 时 attention 的 softmax 只有 1 个元素，理论上应恒为 1.0，输出不应出现 1e5 量级。逐段调试发现 `logits` 出现 NaN。检查 kernel 的 softmax 读法：

```cpp
const int64_t inBase = ((bb * L_ + l) * heads_ + hh) * k2_ * k2_;
DataCopyParams dp;
dp.blockLen = static_cast<uint16_t>(k2p_ * sizeof(float) / 32);
DataCopy(sU_, lGM_[inBase + i * k2_], dp);
```

而 host 分配的 logits 是：

```cpp
const int64_t nLogit = (heads * k2 * k2 + 15) / 16 * 16;   // 16 for heads=2,k2=1
at::Tensor logits = at::empty({b * L, nLogit}, x.options().dtype(at::kFloat));
```

kernel 把 logits 当成 `[b*L, heads*k2*k2]`（行距 2）来索引，实际行距是 `nLogit=16`；`inBase` 指向的是 flat 数组里的错误位置，读到别的行/别的 head 的值。更糟的是，`baF`（attention Linear 的 bias）只分配了 `heads*k2*k2=2` 个 float，而 GEMM 的 N=nLogit=16 会读 14 个越界 float，把垃圾/NaN 写进 logits 的 slack 列；softmax 的错位读再把这些 NaN 读进来，传播到 bmm/输出。

## 适用场景

- 工程形态：kernel 直调；host 为 GEMM 的 N 做了 16 对齐/pad，而下游 kernel 仍按逻辑宽度（`heads*k2*k2`）索引。
- API 路径：host 的 `at::empty({rows, nLogit})` / `at::zeros({nLogit})` + `narrow.copy_`；kernel 的 `DataCopy` 行偏移与 `blockLen`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0。
- 适用粒度：operator_family（GEMM 输出 + 下游逐行处理的 kernel）。
- 路线优先级：recommended_fastpath。
- 明确不适用/未验证场景：host 不 pad N、逻辑宽度等于物理宽度时不会触发；其他 pad 规则未验证。

## 根因

两个“逻辑宽度 vs 物理宽度”不一致：

1. **logits 的行距**：host 为了让 GEMM 的 N 是 16 的倍数，把每行的列数 pad 到 `nLogit`；kernel 却用 `heads*k2*k2` 作为行距（`inBase = ((bb*L+l)*heads + hh)*k2*k2`）。当 `heads*k2*k2 < nLogit` 时，kernel 读到的不是本行本 head 的 logits，而是 flat 数组里错位的一段（可能是别的行/别的 head）。
2. **bias 的长度**：`baF` 只分配了 `heads*k2*k2` 个 float，但 GEMM 的 N=nLogit 会从 `baF` 读 N 个 bias；越界部分读到的是相邻内存的垃圾，若为 NaN/Inf 就写进 logits 的 slack 列。

在 `k2=1` 时，softmax 对 1 个元素理论上恒为 1.0，所以这个 bug 可能被“输出恰好没炸”掩盖；一旦 slack 列里的垃圾是 NaN，或者错位读到了 NaN，就会传播成 1e5 量级。

## 解决配方

### kernel：显式传入 logits 的行距 `rs = nLogit`

```cpp
// before
__aicore__ inline void Init(GM_ADDR logit, GM_ADDR out, int64_t b, int64_t L, int64_t heads,
                            int64_t k2, int64_t k2p, float scale, TPipe *pipe)
...
const int64_t inBase = ((bb * L_ + l) * heads_ + hh) * k2_ * k2_;
dp.blockLen = static_cast<uint16_t>(k2p_ * sizeof(float) / 32);
DataCopy(sU_, lGM_[inBase + i * k2_], dp);

// after
__aicore__ inline void Init(GM_ADDR logit, GM_ADDR out, int64_t b, int64_t L, int64_t heads,
                            int64_t k2, int64_t k2p, int64_t rs, float scale, TPipe *pipe)
...
const int64_t inBase = (bb * L_ + l) * rs_ + hh * k2_ * k2_;
dp.blockLen = static_cast<uint16_t>((((k2_ + 7) / 8) * 8) * sizeof(float) / 32);
DataCopy(sU_, lGM_[inBase + i * k2_], dp);
```

entry point 同步加 `rs` 参数：

```cpp
extern "C" __global__ __aicore__ void ol_softmax(GM_ADDR logit, GM_ADDR out, int64_t b, int64_t L,
                                                 int64_t heads, int64_t k2, int64_t k2p, int64_t rs,
                                                 float scale)
{
    TPipe pipe;
    OlSoftmax p;
    p.Init(logit, out, b, L, heads, k2, k2p, rs, scale, &pipe);
    p.Process();
}
```

host 侧：

```cpp
int64_t bv = b, Lv = L, hv = heads, k2v = k2, k2pv = k2p, rs = nLogit;
float scv = static_cast<float>(1.0 / std::sqrt(static_cast<double>(hd)));
EXEC_KERNEL_CMD(ol_softmax, bd, lP, aP, bv, Lv, hv, k2v, k2pv, rs, scv);
```

### host：bias 也 pad 到 nLogit

```cpp
// before
at::Tensor baF = ba.to(at::kFloat).contiguous();

// after
at::Tensor baF = at::zeros({(heads * k2 * k2 + 15) / 16 * 16}, x.options().dtype(at::kFloat));
baF.narrow(0, 0, heads * k2 * k2).copy_(ba.to(at::kFloat));
```

规则：
1. 任何被 pad 过的 GEMM 输出，下游 kernel 必须显式接收“物理行距”，不能假设行距等于逻辑宽度；
2. GEMM 的 bias 长度必须 ≥ N（物理宽度），不足部分补零；
3. 读 logits 时只读 `round8(k2)` 个 float（32B 对齐），不要把整个 `k2p` 都读进来；`k2p` 是给 bmm 的 pad 宽度，不是 softmax 的读宽。

## 设计决策

- 选择传 `rs` 参数而不是在 kernel 内用 `heads*k2*k2` 硬编码：host 可能因对齐/pad 改变物理行距，传参让 kernel 不依赖 host 的内部布局。
- 选择把 bias pad 到 nLogit 而不是在 kernel 里只读前 `heads*k2*k2` 个：GEMM 的 N 已经是 nLogit，bias 必须匹配；在 host 补零最简单。
- 选择只读 `round8(k2)` 而不是 `k2p`：减少无用的数据搬运，也避免把 slack 列（可能未初始化）读进 softmax。

## 预防

- host 里出现 `nLogit`/`innerP`/`nPad` 这类“物理宽度”时，把所有下游 kernel 的行距参数列出来，逐一确认传的是物理宽度。
- GEMM 的 bias/scale 张量长度必须与 N 对齐；在 host 加 `TORCH_CHECK(bias.numel() >= N)`。
- 对 `k2=1` 的退化 case 也要测；它可能掩盖错位读。

## 验证信号

来源：在 310P 上运行 `55_OutlookAttention` 的 `check55.py` 与 stage 对拍。

- before：case 2 `FAIL matched=0.7869 MERE=2.119e-01 maxabs=1.390e+05 viol=154624`；`logits` 出现 NaN（来源平台：310p；证据等级：tool_observed）。
- after：`logits max=5.960e-08 mean=2.619e-09 refmax=1.621e+00`（不再 NaN）；cases 0–4 `SUMMARY 5/5 PASS`，case 2 `PASS matched=0.9987 maxabs=2.434e-04 MERE=1.916e-06`（来源平台：310p；证据等级：tool_observed）。
- 全量最终 47/50；剩余 case 42 的间歇 race/cap 与本卡无关（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 本卡针对“host pad N、kernel 按逻辑宽度索引”的错位；如果 host 不 pad N，`rs == heads*k2*k2`，本修复是恒等。
- 只验证了 `k2` 为 1/2/3 的形状；更大的 `k2`（k² 到 81）在 trace 的后续 case 中运行，但未单独对拍 logits 的每一行。
- 未验证 `nLogit` 为 0 或 `heads*k2*k2` 大于 nLogit 的边界（理论上不会，因为 nLogit 是 round16 后的上界）。

### 未决项

1. 在 host 加布局自检：`logits` 的行距、`baF` 的长度、`ol_softmax` 的 `rs` 必须一致。
2. 验证 `k2` 很大（k²=81）时 `blockLen = round8(k2)*4/32` 的 32B 对齐和 UB 容量。
3. 检查其他算子（50/57/100）是否有“host pad N、kernel 按逻辑宽度索引”的同型问题。
- 同算子不同根因：另见 [head_dim_non16_pad_scatter](head_dim_non16_pad_scatter.md)、[multibatch_scratch_row_pitch](multibatch_scratch_row_pitch.md)。三张卡分别是 head 块 hdP 散射、ol_softmax 行距+bias、per-batch scratch 行距，必须分别修复，勿合并成聚合卡，也勿互相套用配方。

## 坏实践

- host 把 N pad 到 16 的倍数，kernel 仍用逻辑宽度做行距。
- bias 只分配逻辑长度，却让 GEMM 按物理 N 读。
- 只测 k2>1 的 case，忽略 k2=1 的退化路径可能掩盖错位。

## 误诊

- 误诊为“softmax 公式错”：k2=1 时 softmax 恒为 1，公式不可能产生 1e5；实际是读到了 NaN。
- 误诊为“pooled 的 fp32 喂 half GEMM”：那是另一个 NaN 源（见 precision-10）；本卡的 NaN 来自 logits/bias 的 pad 区。
- 误诊为“GEMM 的 N=16 不支持”：N=16 是合法的 16 对齐；问题是 bias 长度和下游行距。
