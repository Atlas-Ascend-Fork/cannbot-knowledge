---
type: "Runbook"
title: "PPA sp_wq：先求均值再 1×1 conv，fp32 不可用"
description: "1×1 conv + 全局池化可交换为“先空间均值再 1×1 conv”，fp16/bf16 可省 b·c2·c·hw 的 MAC；fp32 因均值多一次 fp16 取整而挂门。补充实例：PPA channel 分支 conv@softmax 折叠为 W@(x@s)"
tags: [task.optimization, topic.precision, topic.data_movement]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# PPA sp_wq：先求均值再 1×1 conv，fp32 不可用

## 现象

ParallelPolarizedSelfAttention 的 v1 实现是 golden 的 dtype-faithful 同算子链，9-case 非 bf16 子集性能只有 0.97×（median 0.98，min 0.89/max 1.02），过不了 1.0× 门。结构性优化之一针对 spatial 分支的 `sp_wq`：

```cpp
// before：全分辨率 1×1 conv，再做 (1,1) 全局池化
at::Tensor sp_wq_conv = at::conv2d(x, w_sp_wq, b_sp_wq);                // [b,c2,h,w]
at::Tensor sp_wq_pool = at::adaptive_avg_pool2d(sp_wq_conv, {1, 1});
```

改为"先对 x 求 H,W 空间均值，再对均值做 1×1 conv"：

```cpp
// after（fast path）
at::Tensor xm = at::mean(x, {2, 3}, /*keepdim=*/true);              // [b,c,1,1]
sp_wq_pool = at::conv2d(xm, w_sp_wq, b_sp_wq);                      // [b,c2,1,1]
```

初版对所有 dtype 生效，代表性 case 的精度结果：

```
case  2 FAIL matched=0.6100 maxabs=2.269e-03 MERE=1.086e-04 viol=127  accuracy checks failed
case  9 PASS matched=1.0000 maxabs=8.249e-05 MERE=3.498e-06 viol=0
case 10 PASS matched=0.9929 maxabs=6.700e-04 MERE=4.192e-05 viol=0
case  0 PASS matched=0.9994 maxabs=7.812e-03 MERE=5.308e-06 viol=0
case  4 PASS matched=0.9997 maxabs=7.812e-03 MERE=2.160e-06 viol=0
case 12 PASS matched=1.0000 maxabs=3.906e-03 MERE=8.253e-07 viol=0
case  6 PASS matched=0.9695 maxabs=6.250e-02 MERE=2.419e-03 viol=0  cpu-ref
case 20 PASS matched=0.9974 maxabs=6.250e-02 MERE=1.472e-03 viol=0  cpu-ref
SUMMARY 7/8 PASS
```

fp32 的 case 2 失败（matched 0.61、viol=127），fp16/bf16 通过。按 dtype 门控（`x.scalar_type() != at::kFloat`）后 8/8 PASS。为了救 fp32，又尝试"先对 fp16(x) 求均值，再做 fp16 mean 的 hi/lo 两段 conv"，case 10 仍 FAIL（matched=0.7296、maxabs=1.256e-3、MERE=1.037e-4），最终 fp32 保留 golden 字面路径。

## 适用场景

- 工程形态：host 组合迁移 / 算子内分支优化。
- API 路径：`at::conv2d` 1×1 + `at::adaptive_avg_pool2d({1,1})` → `at::mean({2,3})` + `at::conv2d`。
- 验证过的平台与 CANN 版本：310P（Ascend310P3，dav-m200）+ CANN 9.0.0，torch_npu 2.9.0.post2。
- 适用粒度：same_operator（PPA / 带全局池化的 1×1 conv 分支）。
- 路线优先级：recommended_fastpath（fp16/bf16）；fp32 为 safety_fallback（保留字面路径）。
- 不适用 / 未验证场景：fp32 输出（会挂门）；channel 数很小且 hw 很大的 fp32 case（误差最差）；其他平台未验证。

## 根因

数学上，1×1 conv 与空间均值可交换：

```
pool(conv1x1(x))_o = (1/hw) Σ_p Σ_c W_{o,c} x_{c,p} + b_o
                    = Σ_c W_{o,c} · mean_p(x_{c,p}) + b_o
                    = conv1x1(mean(x))_o
```

但在 310P 上，golden 的 conv1x1 内部把每个位置的 `x_{c,p}` 先舍入到 fp16，再 fp32 累加、fp32 输出；池化是对这些 fp32 输出取平均。因此 golden 的池化值 ≈ `mean_p Σ_c W·fp16(x_{c,p})`，每个位置的 fp16 舍入误差在 hw 个位置上**相互抵消**，相对误差约 `2^-11 / √hw`。

我们的"先均值再 conv"只对均值做一次 fp16 舍入，相对误差约 `2^-11 ≈ 4.9e-4`，不会随 hw 平均掉。以本 case 的 hw≈6×10³ 为例，√hw≈78，golden 的有效误差约 `4.9e-4/78 ≈ 6e-6`，而我们的约 `4.9e-4`，相差约 78 倍。fp32 门要求 matched≥0.9（rel≤1.22e-4），所以 case 2 的 matched 掉到 0.61、viol=127。fp16/bf16 的输出容差更宽（fp16 rel_thr≈9.8e-4），所以能过。

hi/lo 方案（`xm = mean(fp16(x)); mh=fp16(xm); ml=fp16(xm-mh); conv(mh)+conv(ml)`）只把"均值表示"补到 ~1e-7，但没有复刻 golden 的"逐位置 fp16 操作数再平均"路径；case 10（c=16，小 channel）仍差 1.26e-3，说明残余差异不只在均值的表示精度上。

## 设计决策

- 按 dtype 门控：fp16/bf16 启用快速路径，fp32 保留字面路径；提供 `PPA_FAST_POOL=0` 环境开关用于回退。
- 没有为了 fp32 的收益而放宽容差；fp32 的 10 个 case 保持 0.95-1.0× 的字面路径。
- hi/lo 均值方案被放弃：实现复杂度高且 case 10 仍失败（matched 0.7296）。
- 该优化与 channel 分支折叠一起，把 #57 的 9-case 子集从 0.97× 提到 1.159×；单项贡献未隔离。

## 系统信息

- toolchain：CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2.dev20260410。
- SOC：Ascend310P3（dav-m200），device 5。
- 相关文件（trace 内实际读写）：
  - `/home/<user>/ported_ops/310P/L4/57_ParallelPolarizedSelfAttention/op_host/parallel_polarized_attention.cpp`
  - `/home/<user>/ported_ops/310P/L4/57_ParallelPolarizedSelfAttention/model_new_ascendc.py`
  - `/home/<user>/ported_ops/310P/L4/57_ParallelPolarizedSelfAttention/perf/performance_batch{1,2,3}.json`（性能分片）
- benchmark：`57_ParallelPolarizedSelfAttention.py`（spatial 分支 `agp(sp_wq(x))`）。

## 完整代码

修复前（全分辨率 conv + pool）：

```cpp
// op_host/parallel_polarized_attention.cpp（before）
at::Tensor sp_wq_conv = at::conv2d(x, w_sp_wq, b_sp_wq);                // [b,c2,h,w]
at::Tensor sp_wq_pool = at::adaptive_avg_pool2d(sp_wq_conv, {1, 1});
at::Tensor sp_wq_out = sp_wq_pool.view({b, -1, 1});                     // [b,c2,1]
at::Tensor sp_wq_sm = at::softmax(sp_wq_out.permute({0, 2, 1}), -1);    // [b,1,c2]
```

修复后（dtype 门控 + env 回退开关）：

```cpp
// op_host/parallel_polarized_attention.cpp（after）
// The reduction is exact in real arithmetic but adds one fp16 rounding of
// the spatial mean, which would break the fp32 output gate; fp16/bf16
// outputs have enough tolerance headroom.  fp32 keeps the literal path.
const char *fastEnv = std::getenv("PPA_FAST_POOL");
const bool fastPool = (fastEnv == nullptr || fastEnv[0] != '0') &&
                      x.scalar_type() != at::kFloat;
at::Tensor sp_wq_pool;
if (fastPool) {
    at::Tensor xm = at::mean(x, {2, 3}, /*keepdim=*/true);              // [b,c,1,1]
    sp_wq_pool = at::conv2d(xm, w_sp_wq, b_sp_wq);                      // [b,c2,1,1]
} else {
    at::Tensor sp_wq_conv = at::conv2d(x, w_sp_wq, b_sp_wq);            // [b,c2,h,w]
    sp_wq_pool = at::adaptive_avg_pool2d(sp_wq_conv, {1, 1});
}
```

被放弃的 fp32 hi/lo 方案（verbatim，仅作负例）：

```cpp
// fp32 gate: the golden's conv operands are fp16(x), and the pooled
// value must stay fp32-accurate.  Average fp16(x) in fp32, then run
// the tiny conv on the hi/lo split of that mean (both halves are
// exactly fp16-representable, so the vendor conv sees the same
// operands it would in the golden path).
at::Tensor xh = x.to(at::kHalf).to(at::kFloat);
at::Tensor xm = xh.mean({2, 3}, /*keepdim=*/true);
at::Tensor mh = xm.to(at::kHalf).to(at::kFloat);
at::Tensor ml = (xm - mh).to(at::kHalf).to(at::kFloat);
sp_wq_pool = at::conv2d(mh, w_sp_wq, b_sp_wq) + at::conv2d(ml, w_sp_wq);
```

## 性能影响

同一 #57 实现的 9-case 子集（fp16/fp32 混合）在启用"sp_wq 均值快速路径 + channel 分支折叠"后，从 **0.97×** 提升到 **1.159×**（median 1.164，min 0.970/max 1.381；来源平台：310p）。其中 fp16 用例 1.125-1.381×，fp32（保留字面路径）0.970-1.022×。该 1.159× 是两项优化的合计，sp_wq 单项贡献未隔离；提升的物理来源是把 spatial 分支的 `b·c2·c·hw` MAC 降到 `b·c2·c`（大 hw case 收益最大）。

## 预防

- 在 310P 上做任何"先归约再线性"的代数重排前，先问：归约后的值是否会被 vendor 算子再舍入一次？如果会，fp32 严格门可能不保。
- 先在小 channel + 大 hw 的 fp32 case 上验证（这是误差最差组合）；本 trace 的 case 2（c=32, hw=6161）就是失败点。
- 给快速路径留 dtype 门与 env 开关，便于回退。
- 不要用 hi/lo 表示精度来替代"逐位置舍入再平均"的路径；两者的误差结构不同。

## 验证信号

本卡来自 310P L4 会话 3 的 ParallelPolarizedSelfAttention 优化（device 5，CANN 9.0.0）：

- 初版快速路径（全 dtype）：case 2 FAIL matched=0.6100、maxabs=2.269e-3、viol=127；fp16/bf16 cases PASS（来源平台：310p；证据等级：tool_observed）
- dtype 门控后 8/8 PASS（fp32 bit-exact；fp16/bf16 matched 0.99+）（来源平台：310p；证据等级：tool_observed）
- fp32 hi/lo 均值方案：case 10 FAIL matched=0.7296、maxabs=1.256e-3、MERE=1.037e-4（来源平台：310p；证据等级：tool_observed）
- v2 全量 50/50 PASS，worst case36 matched=0.9685、viol=0（来源平台：310p；证据等级：tool_observed）
- 9-case 性能 geomean 1.159×（median 1.164，min 0.970/max 1.381），fp16 1.125-1.381×、fp32 0.970-1.022×（来源平台：310p；证据等级：tool_observed）

## 失效边界

- fp32 输出：不适用（本 trace 实测 case 2 matched 0.61）。
- 小 channel、大 hw：误差最大；c=16 的 case 10 即使 hi/lo 也失败。
- 只在该算子的随机输入量级下验证；如果 x 的均值接近 0 或动态范围很大，fp16 均值的相对误差会更大。
- 其他平台未验证；其他带全局池化的 1×1 conv 结构可以借鉴，但需重新验证。
- 未决项（优先）：复现并追到机制层——解释为什么 hi/lo 均值仍不能让 case 10 过门（是 conv 的逐位置操作数舍入不可交换，还是 softmax 放大），并给出 fp32 下可证明等价的快速路径（若有）。

## 坏实践

- 把"数学等价"当成"数值等价"直接全 dtype 上线；在 310P 上 fp32 门的余量很小。
- 看到 case 9/10 fp32 通过就认为 fp32 安全（case 2 的小 channel 才是最坏组合）。
- 用 hi/lo 补均值精度来"修"一个本质上是"逐位置舍入顺序"的差异。
- 为了过门而放宽容差或改 golden。

## 误诊

- 初版实现时 agent 已经预判 fp32 可能失败，但仍先全 dtype 上线再测；case 9/10 的 fp32 通过一度让判断摇摆，直到 case 2 FAIL 才确认必须按 dtype 门控。
- hi/lo 方案看起来"把均值精度补到 1e-7 就应该等价"，但 case 10 的 1.26e-3 差异说明误差来源不是均值表示精度，而是 golden 的逐位置 fp16 操作数路径。

## 补充实例：PPA channel 分支 conv@softmax 折叠为 W@(x@s)

### 现象

ParallelPolarizedSelfAttention 的 channel 分支在 golden 中是"全分辨率 1×1 conv → 对位置 softmax → 与 conv 输出做 matmul"：

```python
ch_wv_out = ch_wv(x).view(b, c2, -1)          # [b,c2,hw]
ch_wq_out = ch_wq(x).view(b, -1, 1)           # [b,hw,1]
ch_wq_out = F.softmax(ch_wq_out, dim=1)       # 对位置 softmax
ch_wz_out = torch.matmul(ch_wv_out, ch_wq_out).unsqueeze(-1)  # [b,c2,1,1]
```

v1 实现是忠实镜像，9-case 性能 0.97×。会话把 channel 分支折叠为"先对 x 做位置加权和，再乘 W"：

```cpp
at::Tensor xw = at::matmul(x.view({b, c, h * w}), ch_wq_out);   // [b,c,1]
at::Tensor wv2d = w_ch_wv.view({c2, c});
ch_wz_out = (at::matmul(wv2d, xw) + b_ch_wv.view({1, c2, 1})).view({b, c2, 1, 1});
```

fp16/bf16 通过；fp32 的代表性 case 全部 FAIL：

```
case  2 PASS matched=0.9782 maxabs=1.227e-03 MERE=3.605e-05 viol=0
case  9 FAIL matched=0.7919 maxabs=1.985e-03 MERE=6.833e-05 viol=270  accuracy checks failed
case 10 FAIL matched=0.8135 maxabs=2.058e-03 MERE=5.471e-05 viol=24   accuracy checks failed
case 27 FAIL matched=0.7987 maxabs=1.307e-03 MERE=6.093e-05 viol=0    accuracy checks failed
case 30 FAIL matched=0.7994 maxabs=2.001e-03 MERE=6.073e-05 viol=37   accuracy checks failed
case 32 PASS matched=0.9950 maxabs=1.953e-03 MERE=6.080e-05 viol=0
SUMMARY 2/6 PASS
```

因此 fp32 保留字面路径，fp16/bf16 启用折叠。最终 v2 全量 50/50 PASS，9-case 性能 geomean 1.159×（与 sp_wq 优化合计）。

### 适用场景

- 工程形态：host 组合迁移 / 算子内分支优化。
- API 路径：`at::conv2d` 1×1 + `at::softmax(dim=1)` + `at::matmul` → `at::matmul(x, s)` + `at::matmul(W, xw)`。
- 验证过的平台与 CANN 版本：310P（Ascend310P3，dav-m200）+ CANN 9.0.0，torch_npu 2.9.0.post2。
- 适用粒度：same_operator（PPA / 带位置 softmax 的 1×1 conv 分支）。
- 路线优先级：recommended_fastpath（fp16/bf16）；fp32 为 safety_fallback（字面路径）。
- 不适用 / 未验证场景：fp32 输出（实测 matched 0.79-0.81）；softmax 不是对"求和为 1"的维度做的情况；其他平台未验证。

### 根因

数学上，softmax 权重满足 `Σ_p s_p = 1`，所以：

```
Σ_p s_p · (W x_p + b) = W · (Σ_p s_p x_p) + b
```

即全分辨率 1×1 conv（`b·c2·c·hw` MAC）可以折叠成"先对 x 做位置加权和（`b·c·hw`），再乘 W（`b·c2·c`）"。

fp32 失败的原因是数值路径而不是代数：golden 在 `torch.matmul(ch_wv_out, ch_wq_out)` 时会把 `ch_wv_out`（conv 输出，fp32）**再舍入到 fp16**；我们的折叠路径把 `x @ s` 的结果舍入到 fp16，两者的舍入对象与顺序不同。golden 的逐位置 conv 输出舍入误差在位置 softmax 加权下会部分抵消（权重和为 1），但当 channel 数较小（c=16/32）时抵消不充分，残余差异 ~1e-3，超过 fp32 门（rel 1.22e-4）。fp16/bf16 的容差更宽（fp16 rel_thr≈9.8e-4），可以吸收。

### 设计决策

- 与 sp_wq 优化一致，按 dtype 门控：`fastChan = env && x.scalar_type() != at::kFloat`；fp32 保留字面路径。
- 保留 `PPA_FAST_CHANV=0` 环境开关，便于回退。
- 一度尝试把 fp32 也纳入折叠（去掉 dtype 门），6 个 fp32 代表 case 中 4 个 FAIL（matched 0.79-0.81），随后回退。
- bias 在折叠路径中显式加在 `W@(x@s)` 之后（`b_ch_wv.view({1,c2,1})`），与 golden 的 conv bias 语义一致。

### 系统信息

- toolchain：CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2.dev20260410。
- SOC：Ascend310P3（dav-m200），device 5。
- 相关文件（trace 内实际读写）：
  - `/home/<user>/ported_ops/310P/L4/57_ParallelPolarizedSelfAttention/op_host/parallel_polarized_attention.cpp`
  - `/home/<user>/ported_ops/310P/L4/57_ParallelPolarizedSelfAttention/perf/performance_batch{1,2,3}.json`
  - `/home/<user>/ported_ops/310P/L4/57_ParallelPolarizedSelfAttention/OPTIMIZATION_STATE.md`
- benchmark：`57_ParallelPolarizedSelfAttention.py`（channel 分支 `ch_wz`）。

### 完整代码

修复前（字面路径）：

```cpp
// op_host/parallel_polarized_attention.cpp（before）
// ---- channel branch ----
at::Tensor ch_wv_out = at::conv2d(x, w_ch_wv, b_ch_wv).view({b, c2, -1});
at::Tensor ch_wq_out = at::conv2d(x, w_ch_wq, b_ch_wq).view({b, -1, 1});
ch_wq_out = at::softmax(ch_wq_out, 1);
at::Tensor ch_wz_out = at::matmul(ch_wv_out, ch_wq_out).unsqueeze(-1);  // [b,c2,1,1]
```

修复后（非 fp32 折叠，fp32 保留字面）：

```cpp
// op_host/parallel_polarized_attention.cpp（after）
// ---- channel branch ----
at::Tensor ch_wq_out = at::conv2d(x, w_ch_wq, b_ch_wq).view({b, -1, 1});
ch_wq_out = at::softmax(ch_wq_out, 1);
// softmax over positions sums to 1, so
//   sum_p s_p * (W x_p + bias) == W (sum_p s_p x_p) + bias.
// Folding the full-resolution c->c2 conv away saves b*c2*c*hw MACs;
// it re-rounds the conv output through fp16 (the golden's matmul does the
// same cast on the conv output, in a different order), so fp32 keeps the
// literal path.
const char *chEnv = std::getenv("PPA_FAST_CHANV");
const bool fastChan = (chEnv == nullptr || chEnv[0] != '0') &&
                      x.scalar_type() != at::kFloat;
at::Tensor ch_wz_out;
if (fastChan) {
    at::Tensor xw = at::matmul(x.view({b, c, h * w}), ch_wq_out);       // [b,c,1]
    at::Tensor wv2d = w_ch_wv.view({c2, c});
    ch_wz_out = (at::matmul(wv2d, xw) + b_ch_wv.view({1, c2, 1}))
                    .view({b, c2, 1, 1});
} else {
    at::Tensor ch_wv_out = at::conv2d(x, w_ch_wv, b_ch_wv).view({b, c2, -1});
    ch_wz_out = at::matmul(ch_wv_out, ch_wq_out).unsqueeze(-1);         // [b,c2,1,1]
}
```

### 性能影响

该折叠与 sp_wq 的均值快速路径一起，把 #57 的 9-case 子集从 **0.97×** 提到 **1.159×**（median 1.164，min 0.970/max 1.381；来源平台：310p）。最终分批组装的逐 case 数据（fp16）：1.259/1.279/1.381/1.125/1.315/1.164；fp32（保留字面）：1.022/0.970/0.997。折叠的物理收益是把 channel 分支的全分辨率 1×1 conv 从 `b·c2·c·hw` MAC 降到 `b·c·hw + b·c2·c`，在大 hw case 上收益最大。单项贡献未隔离。

### 预防

- 在 310P 上做"先加权和再线性"的折叠前，先确认 golden 在折叠点是否还有一次 fp16 cast；如果有，fp32 严格门可能不保。
- 先在小 channel 的 fp32 case 上测（本 trace 的 c=16/32 case 是失败点）；fp16/bf16 可以放宽。
- 保留 dtype 门与 env 开关；不要为了少量 fp32 case 的收益牺牲正确性。
- 不要用单次大 case 的夸张加速比（例如 4.086×）作为优化收益的证据，先确认采集有效（同代码复测为 1.315×）。

### 验证信号

本卡来自 310P L4 会话 3 的 ParallelPolarizedSelfAttention 优化（device 5，CANN 9.0.0）：

- fp32 折叠：cases 9/10/27/30 FAIL，matched 0.7919/0.8135/0.7987/0.7994，viol 270/24/0/37；cases 2/32 PASS（来源平台：310p；证据等级：tool_observed）
- 回退 fp32 门后 v2 全量 50/50 PASS，worst case36 matched=0.9685、viol=0（来源平台：310p；证据等级：tool_observed）
- 9-case 性能 geomean 1.159×（median 1.164，min 0.970/max 1.381）（来源平台：310p；证据等级：tool_observed）
- 最终逐 case：fp16 1.125-1.381×；fp32 0.970-1.022×（来源平台：310p；证据等级：tool_observed）

### 失效边界

- fp32 输出：不适用（实测 matched 0.79-0.81）。
- c=16/32 的小 channel 是最坏情况；c 更大时 golden 的逐位置舍入误差抵消更好，但 fp32 仍不建议启用（本 trace 未找到安全的 fp32 变体）。
- 要求 softmax 的维度权重和为 1；如果 golden 对非归一化权重做加权，代数折叠不成立。
- 其他平台未验证；其他"conv→softmax→matmul"结构可以借鉴，但需重新验证 fp32 门。
- 未决项（优先）：复现并追到机制层——量化 golden 的逐位置 conv 输出 fp16 cast 与折叠路径 `x@s` cast 的误差差异，解释为什么 c=32 的 case 32 能过而 c=32 的 case 27 不能过（位置数/权重分布的影响）。

### 坏实践

- 把 4.086× 的单次读数当成真实收益：同一 v2 代码后续测得 1.315×，4.086× 对应 asc 侧的采集截断伪值（单次采集截断，非同代码真实收益）。
- 去掉 fp32 门直接全 dtype 折叠；6 个 fp32 代表 case 里 4 个 FAIL。
- 只报加速比不报精度：该折叠在 fp32 上是明确负结果。

### 误诊

- 折叠后第一次大 case 测得 4.086×，agent 一度认为"channel collapse 移除了全分辨率 conv 的大量 MAC，收益巨大"；后续同代码复测只有 1.315×，确认 4.086× 是 asc 侧采集截断，不是真实加速。
- fp32 折叠失败时，agent 曾推测"golden 的额外 fp16 cast 会在位置维平均掉"，但实测 c=16 的 case 10 matched 0.8135，说明平均不充分；该推测被证伪。
