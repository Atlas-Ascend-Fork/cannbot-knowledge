---
type: "Runbook"
title: host pad 用 constant_pad_nd 避开 AI_CPU
description: 310P 上 at::zeros + narrow.copy_ 做行/列 padding 会被派发到 AI_CPU 的 ViewCopy；改用 constant_pad_nd 留在 AIV，小 shape 例的耗时明显下降。补充实例：side<8 的 host pad 落 AI_CPU，改为 kernel 掩码
tags: [task.optimization, topic.performance.analysis, topic.data_movement.layout_transform, topic.memory]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# host pad 用 constant_pad_nd 避开 AI_CPU

## 现象

给 `18_SelfAttention` 做性能门时，profile 显示 host 侧的 padding/layout 占了主要时间：88% 是 AI_CPU 的 `ViewCopy`。host 里有多处“先 `at::zeros` 再用 `narrow().copy_()` 填一块”的写法：

```cpp
at::Tensor xpad = x16;
if (Dp != D) {
    xpad = at::zeros({BS, Dp}, opt16);
    xpad.narrow(1, 0, D).copy_(x16);
}

auto padWeight = [&](const at::Tensor &w) {
    at::Tensor wp = at::zeros({Dp, Dp}, opt16);   // [out=D..Dp, in=D..Dp]
    wp.narrow(0, 0, D).narrow(1, 0, D).copy_(w.to(at::kHalf));
    return wp;
};

auto toHeads = [&](const at::Tensor &c) {
    at::Tensor out = at::zeros({B, H, Sp, dhp}, opt16);
    // one copy_ carries both the dtype cast and the [B,S,H,dh] -> [B,H,S,dh] permutation
    out.narrow(2, 0, S).narrow(3, 0, dh).copy_(
        c.narrow(1, 0, D).view({B, S, H, dh}).permute({0, 2, 1, 3}));
    return out;
};
```

torch_npu 会把这种“不同 row pitch 的 `narrow.copy_`”派发成 AI_CPU 的 `ViewCopy`，单次延迟远高于 AIV 路径；`padWeight` 每个 forward 被调 4 次（q/k/v/wo），`toHeads` 也被调多次，累计非常可观。与此同时，我们的 kernel 本身只占很小一部分。

## 适用场景

- 工程形态：kernel 直调；host 侧对 GEMM 输入/权重/输出做 pad、reshape、permute、dtype cast。
- API 路径：`at::zeros + narrow.copy_` vs `at::constant_pad_nd`；`narrow + contiguous` vs 直接让 GEMM 只写有效列。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0，torch_npu 2.9。
- 适用粒度：operator_family（host 侧 pad/layout 是 310P 的常见瓶颈）。
- 路线优先级：recommended_fastpath。
- 明确不适用/未验证场景：如果 padding 不是瓶颈（kernel 本身占主导），改 `constant_pad_nd` 的收益有限；其他平台的派发行为未验证。

## 根因

`at::zeros(shape, opt)` + `narrow(...).copy_(src)` 在 torch_npu 上不是“一次 fused pad”，而是：
1. 分配/清零一个目标张量（可能是一个 kernel）；
2. 对 `narrow` 出来的非连续视图做 `copy_`，由于源/目的 row pitch 不同，torch_npu 的 dispatcher 会把它落到 AI_CPU 的 `ViewCopy`（而不是 AIV 的 copy kernel）。

AI_CPU 单步的延迟远高于 AIV：本 trace 的 profile 里 `ViewCopy` 是主要耗时项；对小 shape 算子，这直接决定了性能门的成败。

`constant_pad_nd` 是 fused pad，torch_npu 会走 AIV 的 PadV3/Copy 路径，不需要 AI_CPU 的 ViewCopy。

## 解决配方

before（zeros + narrow.copy_）：

```cpp
at::Tensor xpad = x16;
if (Dp != D) {
    xpad = at::zeros({BS, Dp}, opt16);
    xpad.narrow(1, 0, D).copy_(x16);
}
auto padWeight = [&](const at::Tensor &w) {
    at::Tensor wp = at::zeros({Dp, Dp}, opt16);
    wp.narrow(0, 0, D).narrow(1, 0, D).copy_(w.to(at::kHalf));
    return wp;
};
auto toHeads = [&](const at::Tensor &c) {
    at::Tensor out = at::zeros({B, H, Sp, dhp}, opt16);
    out.narrow(2, 0, S).narrow(3, 0, dh).copy_(
        c.narrow(1, 0, D).view({B, S, H, dh}).permute({0, 2, 1, 3}));
    return out;
};
```

after（constant_pad_nd）：

```cpp
at::Tensor xpad = x16;
if (Dp != D) {
    // oneshot pad: at::zeros + narrow.copy_ with a row-pitch mismatch is dispatched to
    // an AI_CPU ViewCopy is far slower than the AIV path (absolute timing lives in the
    // .build manifest); constant_pad_nd stays on AIV.
    xpad = at::constant_pad_nd(x16, {0, Dp - D}, 0.0);
}
auto padWeight = [&](const at::Tensor &w) {
    return at::constant_pad_nd(w.to(at::kHalf), {0, Dp - D, 0, Dp - D}, 0.0);
};
auto toHeads = [&](const at::Tensor &c) {
    // transpose + cast + zero pad as AIV kernels (see the xpad note above)
    auto pm = c.narrow(1, 0, D).view({B, S, H, dh}).permute({0, 2, 1, 3}).contiguous();
    return at::constant_pad_nd(pm.to(at::kHalf), {0, dhp - dh, 0, Sp - S}, 0.0);
};
```

输出侧 `opad` 的同类修复：

```cpp
// before
opad = at::zeros({B, S, Dp}, opt16);
opad.narrow(2, 0, D).copy_(
    o.narrow(2, 0, S).narrow(3, 0, dh).permute({0, 2, 1, 3}).reshape({B, S, D}));
// after
opad = at::constant_pad_nd(
    o.narrow(2, 0, S).narrow(3, 0, dh).permute({0, 2, 1, 3}).contiguous()
        .view({B, S, D}).to(at::kHalf), {0, Dp - D}, 0.0);
```

规则：
1. 所有“zeros + narrow.copy_”的 pad 都改用 `constant_pad_nd`；
2. `constant_pad_nd` 的 pad 参数顺序是“最后一维的左右、再前一维的左右…”；
3. 如果 padding 后紧接 permute，先 permute+contiguous 再 pad（或先 pad 再 permute，取决于哪条路径不进 AI_CPU）。

## 设计决策

- 选择 `constant_pad_nd` 而不是手写 AIV pad kernel：fused pad 已经存在且走 AIV，改 host 一行即可；手写 kernel 要处理 dtype/布局，收益不一定更大。
- 选择在 `toHeads` 里先 permute+contiguous 再 pad：permute+contiguous 走 AIV 的 Transpose/PadV3，比 AI_CPU ViewCopy 快；顺序可以按 profile 调整。
- 没有把 pad 全部移到自研 kernel：host 的布局是 P2 允许的元数据/拷贝，不值得为它写 kernel。

## 预防

- 在 310P 上看到 host 侧 padding/permute 占比高，先查 `zeros + narrow.copy_` 和 `narrow + contiguous`；这两类最容易落 AI_CPU。
- profile 里出现 `ViewCopy`（Task Type=AI_CPU）就是信号；不要只看 kernel 时间。
- pad 之后如果要进 GEMM，尽量让 GEMM 的 N 等于有效列，避免“写 pad 再裁掉”。

## 验证信号

来源：在 310P 上用 torch_npu profiler 与官方 `msprof_profile_run.sh --quick` 对 `18_SelfAttention` 做前后对比；精度用 `precision/test_self_attention_precision.py`。

- 修复前 profile：88% 时间在 AI_CPU 的 `ViewCopy`；其单次延迟远高于 AIV 路径（来源平台：310p；证据等级：tool_observed）。
- 修复后精度：`SUMMARY: dev 50/50`（`dev_ratio` 全部 ≥0.9，`det=True`）；cpu 参考列仍为 34/50（已知 fp32 门只认 device golden）（来源平台：310p；证据等级：tool_observed）。
- 同一参考（冻结 golden）下的小 shape 例比值：case 0 从 `0.08x` 提升到 `0.53x`，case 9 从 `0.07x` 提升到 `0.67x`，case 1 从 `1.63x` 提升到 `2.89x`（参照路线：冻结 golden；来源平台：310p；证据等级：tool_observed）。
- 后续权重 pad 缓存后，op 18 在空载窗口的 gate 比值达到 `1.18x`（参照路线：冻结 golden；来源平台：310p；证据等级：tool_observed）；换成 compose 口径后为 `0.51x`（见 performance-01 的口径说明）。

## 失效边界

- 本卡只覆盖 host 侧 pad/permute 的 AI_CPU ViewCopy；如果算子本身 kernel 占主导，收益有限。
- `constant_pad_nd` 对非连续输入可能内部先 contiguous（走 Transpose），顺序不当仍可能有开销；需要按 profile 调。
- 其他 dtype/其他 CANN 版本的 dispatcher 行为未验证；bf16 的 pad 可能走不同路径。

### 未决项

1. 对 `toHeads` 的“先 pad 再 permute”与“先 permute 再 pad”做 A/B，确认哪条路径完全避开 AI_CPU。
2. 验证 bf16/fp16 的 `constant_pad_nd` 是否都走 AIV。
3. 检查 20/44/76 的 host 是否也有同型 `zeros+copy_`，把修复推广。

## 坏实践

- 用 `at::zeros + narrow.copy_` 做 padding，尤其在热路径上多次调用。
- 把 host 的 ViewCopy 当成“不可避免的框架开销”，不去 profile。
- 为了 pad 写一个自研 kernel，却不先试 `constant_pad_nd`。

## 误诊

- 误诊为“kernel 太慢”：profile 显示 88% 在 AI_CPU ViewCopy，kernel 只占小头。
- 误诊为“AI_CPU 是 device 问题”：这是 host 侧 dispatcher 的选择，换写法就能避开。
- 误诊为“pad 一定得用 zeros+copy_”：`constant_pad_nd` 是 fused 的。

## 补充实例：side<8 的 host pad 落 AI_CPU，改为 kernel 掩码

### 现象

`44_CrissCrossAttention` 在 performance 扫描时，所有“有一边 <8”的形状明显慢于另一边 ≥8 的形状。用 torch_npu profiler 看 case 0（`[1,32,7,7]`）：

```text
=== case 0: 25 distinct kernels；Transpose4 是唯一显著项，并伴随 2 个 ViewCopy19[KERNEL_AICPU]
=== case 6: 29 distinct kernels；无显著 Transpose，无 ViewCopy[AI_CPU]
```

（profiler 的 trace 在解析时部分损坏，绝对数字不可靠；但 `Transpose4` + `ViewCopy19[AI_CPU]` 这两个信号在 case 0 出现、case 6 不出现，与“h<8 慢”一致。）

host 的逻辑是：kernel 需要 ≥8 宽的行，所以 h<8 或 w<8 时，host 用 `at::full({bw,8,8}, -1e10)` + `narrow.copy_` 把真实矩阵补到 8×8：

```cpp
if (h < 8) {
    auto pad = at::full({bw, 8, 8}, -1.0e10f, eOpt);
    pad.narrow(1, 0, h).narrow(2, 0, h).copy_(eH.view({bw, h, hStore}).narrow(2, 0, h));
    eH = pad;
    hK = 8;
    ePH = 8;
    eGH = 64;
}
if (w < 8) { ... 同理 ... }
```

这个 `narrow.copy_` 的源/目的 pitch 不同，torch_npu 把它派发到 AI_CPU 的 `ViewCopy`；同时 `at::full`/`view` 还引入额外的 Transpose。

### 适用场景

- 工程形态：kernel 直调；对“小边（<8/16）”的形状做 host 侧 pad/repack。
- API 路径：`at::full + narrow.copy_` vs kernel 直接读 GEMM 的 8 宽行 + `Adds(-1e20)` 掩码 pad lane。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0，torch_npu 2.9。
- 适用粒度：same_operator（44 的 energy GEMM/softmax 结构）；对类似“GEMM 输出按 8 对齐、小边需补零”的算子可参考。
- 路线优先级：recommended_fastpath。
- 明确不适用/未验证场景：如果上游 GEMM 没有把行 pad 到 8 的倍数，kernel 不能直接读 8 宽行；其他对齐粒度未验证。

### 根因

energy GEMM 的每个输出行按 `nStore = round_up(n, 8)` 写出；当 n<8 时，这一行物理上就是 8 列，后 `8-n` 列是 GEMM 的零填充。也就是说，**kernel 需要的数据已经在内存里了**，host 不需要再补一个 8×8 的张量。

host 的 `at::full + narrow.copy_` 做的是“重新分配一个 8×8 的 pad 张量，再把真实 h×w 拷进去”，这：
1. 多一次分配/清零；
2. `narrow.copy_` 的 row pitch 不一致，被派发到 AI_CPU 的 ViewCopy（单次延迟远高于 AIV copy）；
3. 还引入 Transpose/AsStrided 等额外 kernel。

### 解决配方

kernel 侧：小边直接读 8 宽 GEMM 行，并把 pad lane 掩码成 -inf：

```cpp
// 1) row-length bookkeeping
hA_ = hRow & ~7;
wA_ = wRow & ~7;
ovH_ = 8 - (hRow - hA_);
ovW_ = 8 - (wRow - wA_);
hLen_ = hA_ + 8;
wLen_ = wA_ + 8;
// a side below 8 lives in an 8-wide GEMM row (nStore = round_up(n,8)); the
// extra lanes hold the GEMM's zero-padded output and are masked to -inf
padH_ = (hRow < 8) ? (8 - hRow) : 0;
padW_ = (wRow < 8) ? (8 - wRow) : 0;

// 2) read path
if (hRow_ >= 8) {
    if (hA_ > 0) {
        DataCopy(row_, eHGm_[eHOff], hA_);
    }
    DataCopy(row_[hA_], eHGm_[eHOff + hRow_ - 8], 8);
} else {
    DataCopy(row_, eHGm_[eHOff], 8);   // whole 8-wide GEMM row
}
if (wRow_ >= 8) {
    if (wA_ > 0) {
        DataCopy(row_[hLen_], eWGm_[eWOff], wA_);
    }
    DataCopy(row_[hLen_ + wA_], eWGm_[eWOff + wRow_ - 8], 8);
} else {
    DataCopy(row_[hLen_], eWGm_[eWOff], 8);
}

// 3) mask the pad lanes (after the diag mask add)
if (padH_ > 0) {   // lanes [hRow, 8) of the 8-wide row are GEMM zeros
    Adds(row_[hRow_], row_[hRow_], -1.0e20f, padH_);
    PipeBarrier<PIPE_V>();
}
if (padW_ > 0) {
    Adds(row_[hLen_ + wRow_], row_[hLen_ + wRow_], -1.0e20f, padW_);
    PipeBarrier<PIPE_V>();
}
```

host 侧：删除 h<8 / w<8 的 `at::full + narrow.copy_`：

```cpp
// before：h<8 时补 8×8，触发 AI_CPU ViewCopy
if (h < 8) {
    auto pad = at::full({bw, 8, 8}, -1.0e10f, eOpt);
    pad.narrow(1, 0, h).narrow(2, 0, h).copy_(eH.view({bw, h, hStore}).narrow(2, 0, h));
    eH = pad;
    hK = 8; ePH = 8; eGH = 64;
}
// after：energy GEMM 已经按 round_up(n,8) 写零填充，softmax 自己掩码
int64_t hK = h, wK = w, ePH = hStore, ePW = wStore;
int64_t eGH = h * hStore, eGW = w * wStore;
```

规则：
1. 如果上游 GEMM 的行已经按 8（或 16）对齐并零填充，下游 kernel 直接读物理行宽，不要 host 重打包；
2. pad lane 的掩码在 kernel 内用 `Adds(-1e20)`/`Select` 完成，和 softmax 的 -inf 掩码合并；
3. host 删除 pad 后，要保证传给 kernel 的 `hK/wK/ePH/ePW` 等几何参数仍然正确（group 维用真实边长）。

### 设计决策

- 选择 kernel 掩码而不是继续用 host pad：host pad 的 ViewCopy 是主要开销；kernel 已经有 -inf 掩码逻辑，增加两个 `Adds` 成本很低。
- 选择 `-1.0e20f` 作为 pad lane 的掩码值：与 softmax 的 `-inf` 等价（exp 后为 0），且不会产生 Inf/NaN。
- 没有把 pad 移到 GEMM 之前：energy GEMM 本身已经按 8 对齐写零，重复 pad 是浪费。

### 预防

- 在 310P 上，凡是“小边 <8/<16 就 host pad”的逻辑，先确认上游 GEMM 是否已经零填充；如果是，删掉 host pad。
- profile 里看到 `ViewCopy[AI_CPU]` + `Transpose` 同时出现，优先查 host 的 `at::full + narrow.copy_`。
- 精度回归要覆盖 h<8/w<8 的 case；掩码逻辑改错会把 pad lane 的 -1e10 参与 softmax。

### 验证信号

来源：在 310P 上用 torch_npu profiler 与官方 `msprof_profile_run.sh --quick` 对 `44_CrissCrossAttention` 做前后对比；精度用 `precision/prec_run.py`。

- 修复前 profile case 0：`Transpose4` 是唯一显著 kernel，且存在 `ViewCopy19[KERNEL_AICPU]`（trace 部分损坏，但两个信号存在）；case 6 无这两个信号（来源平台：310p；证据等级：tool_observed）。
- 修复后精度：case 0/1/3/6/7/9 全部 `matched=1.000000 maxabs=0.000e+00 pass=True`（来源平台：310p；证据等级：tool_observed）。
- 同一参考（冻结 golden）下的小 shape 例比值：case 0 `0.68x→1.37x`，case 1 `0.75x→1.58x`，case 3 `0.62x→1.26x`（参照路线：冻结 golden；来源平台：310p；证据等级：tool_observed）。
- 后续 12 例样本：`1.26–1.76x` 全部高于 1.0x（参照路线：冻结 golden）；全量 50/50 精度（来源平台：310p；证据等级：tool_observed）。

### 失效边界

- 本卡依赖“energy GEMM 的输出行已经按 8 对齐并零填充”；如果 GEMM 的 `nStore` 不是 8 的倍数，kernel 直接读 8 宽会越界。
- 只验证了 h/w<8 的 pad lane；其他小边（如 8<h<16 的 tail block）仍走原来的 prefix+tail 逻辑，未改动。
- 其他 dtype/其他算子的 GEMM 输出对齐可能不同；不要直接套用 `padH_/padW_`。

#### 未决项

1. 在 host 加断言：`eH/eW` 的物理行宽等于 `round_up(n,8)`，保证 kernel 的 8 宽读安全。
2. 验证 bf16/fp32 下 `-1e20` 掩码的溢出/NaN 行为（本 trace 的 case 是 fp32/fp16/bf16 混合，未单独逐 dtype 验证）。
3. 检查 18/20/76 是否有同型“小 shape host pad”可删。

### 坏实践

- 对小边 <8 的形状在 host 用 `at::full + narrow.copy_` 补 8×8。
- 把 host pad 的 ViewCopy 归因于 kernel 太慢。
- 删除 host pad 后忘记在 kernel 里掩码 pad lane，导致 -1e10 参与 softmax。

### 误诊

- 误诊为“Transpose 是 kernel 必需的布局转换”：它是 host pad 的副作用；删掉 host pad 后 Transpose 消失。
- 误诊为“小 shape 天生慢”：同一 kernel 在 h/w≥8 时更快；慢的是 host 的 pad 路径。
- 误诊为“ViewCopy 很小可以忽略”：profiler trace 部分损坏，ViewCopy 是 AI_CPU 路径、单次延迟远高于 AIV；要看整体 profile 的 AI_CPU 占比。
