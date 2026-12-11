---
type: "Runbook"
title: 310P 数学原语数值对齐实测表
description: dav-m200 上 basic Exp/Ln/Sqrt 与 torch 逐位一致，adv Exp L0 相同、L1-L4 是 Taylor 近似更差，Reciprocal 差 2.8e-3；Sin/Cos 可用且接近精确舍入。补充实例：Taylor Sin/Cos 误差 1e-5，改用平台三角函数；RoPE 与 torch sin/cos 的 1e-7 黑盒差无法消除
tags: [task.debugging, topic.precision, topic.compute.elementwise.math_function, topic.implementation.api_layer.high_level_api]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# 310P 数学原语数值对齐实测表

## 现象

在 310P 上整改多个 fp16/fp32 算子时，需要判断“哪些数值差异来自平台原语、哪些来自自己的算法”。写了一个 `math_probe` 探针（`50_HaloAttention/probes/sm_probe`），对同一组输入逐项比较 basic_api / adv_api 与 torch_npu 的结果：

```text
basic Exp    vs torch: max=0.000e+00 mean=0.000e+00 pct=  0.0% relmax=0.00e+00
adv Exp L0   vs torch: max=0.000e+00 mean=0.000e+00 pct=  0.0% relmax=0.00e+00
adv Exp L1   vs torch: max=5.260e+00 mean=1.114e-01 pct= 99.9% relmax=2.64e-01
adv Exp L2   vs torch: max=1.593e+00 mean=2.673e-02 pct= 99.6% relmax=8.03e-02
adv Exp L3   vs torch: max=3.754e-01 mean=5.221e-03 pct= 98.1% relmax=1.90e-02
adv Exp L4   vs torch: max=7.210e-02 mean=8.581e-04 pct= 95.3% relmax=3.66e-03
adv Sin      vs torch: max=6.855e-07 mean=1.463e-07 pct= 81.5% relmax=2.82e-04
adv Cos      vs torch: max=4.292e-06 mean=3.458e-07 pct= 85.4% relmax=3.60e-04
basic Recip  vs torch: max=4.773e-03 mean=5.797e-04 pct=100.0% relmax=2.82e-03
basic Sqrt   vs torch: max=0.000e+00 mean=0.000e+00 pct=  0.0%
basic Ln     vs torch: max=0.000e+00 mean=0.000e+00 pct=  0.0%
```

这组数据直接改变了后续几个算子的排查方向：Exp/Ln/Sqrt 不是失分点；Reciprocal 是快速近似；adv Exp 的 Taylor 等级越高反而越偏离 torch。

## 适用场景

- 工程形态：kernel 直调；需要在 310P 上选择 exp/ln/sqrt/reciprocal/sin/cos 的实现，或判断精度差异是否来自原语。
- API 路径：basic_api 的 `Exp/Ln/Sqrt/Reciprocal`；adv_api 的 `Exp<T, taylorExpandLevel>`、`Sin/Cos`（`lib/math/exp.h`、`sin.h`、`cos.h`）。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0，torch_npu 2.9。
- 适用粒度：platform_wide。
- 路线优先级：recommended_fastpath（Exp/Ln/Sqrt 用 basic；Reciprocal 用 Newton 细化；Sin/Cos 用 adv）。
- 明确不适用/未验证场景：half/bf16 输入的原语未逐项验证；其他平台未验证。

## 根因/判别方法

这些是平台原语的数值语义，不是“实现 bug”：

1. **`Exp`/`Ln`/`Sqrt`（basic）与 torch_npu 逐位一致**：`max=0`、`pct=0%`。所以在这几个算子上出现的精度差异，不要归因于 Exp/Ln/Sqrt。
2. **`Exp<T,0>`（adv L0）与 basic 相同**：都是硬件指令路径，逐位一致。`Exp<T,1..4>` 是 Taylor 近似，L1–L4 越来越接近精确值，但与 torch 的硬件 exp 不一致；在本 trace 中 L1 的 max 误差高达 5.26（相对 26%），L4 仍有 7.2e-2。结论：**不要用 adv Exp 的 Taylor 等级去“提高精度”**；如果要与 torch 对齐，用 L0/basic。
3. **`Reciprocal`（basic）是快速近似**：`max 4.773e-3`、`mean 5.797e-4`、`relmax 2.82e-3`。在 sigmoid/LayerNorm 等需要 1/(1+exp(-x)) 的地方会引入约 0.2–0.3% 的系统偏差；需要一次 Newton 细化 `r1 = r0*(2 - d*r0)`。
4. **`Sin/Cos` 在 adv_api 可用，且接近精确舍入**：`adv Sin vs torch max 6.855e-7`、`adv Cos vs torch max 4.292e-6`；进一步测 `torch.sin vs fp64 max 6.936e-7`、`torch.cos vs fp64 max 4.446e-6`，与 adv-vs-torch 的数值几乎相同。说明 **adv Sin/Cos 基本是精确舍入，torch 的三角函数才是带 ~1e-7 误差的一方**。这也意味着：如果 golden 用 torch.sin/cos，无法用“更准的 sin/cos”逐位对齐（见 precision 的 54 RoPE 卡）。
5. **`Sqrt`、`Ln` 与 torch 逐位一致**，可以放心用于归一化/开方。

## 解决配方/使用规则

- 需要与 torch device golden 逐位/近逐位对齐：`Exp`/`Ln`/`Sqrt` 用 basic；`Reciprocal` 用 Newton 细化；`Sin/Cos` 用 adv。
- 需要更高的数学精度、而不要求与 torch 对齐：可以用 adv Exp 的 Taylor 等级，但要知道它与 torch 不一致；在本 trace 的精度门场景不采用。
- 需要“更准的 reciprocal”：Newton 一次：
  ```cpp
  Reciprocal(wU_, tU_, n);          // r0 ~ 1/d
  Mul(bU_, wU_, tU_, n);            // d*r0
  Muls(bU_, bU_, -1.0f, n);
  Adds(bU_, bU_, 2.0f, n);          // 2 - d*r0
  Mul(tU_, wU_, bU_, n);            // r1 = r0*(2-d*r0)
  ```
  一次 Newton 把相对误差从 ~2.8e-3 降到约 (2.8e-3)^2 ≈ 8e-6 量级。
- 需要判断“精度差是不是原语”：先跑一个同输入的原语 probe；如果原语 max=0，就不要再换原语。

## 设计决策

- 选择 basic Exp 作为默认：它与 torch 逐位一致，且比 adv Taylor 更快/更省。
- 选择 adv Sin/Cos 而不是自写 Taylor：平台实现更准且更省代码；但要注意它和 torch 的误差方向相反，逐位对齐场景无解。
- 选择 Newton 细化 Reciprocal 而不是“直接 Div”：在 310P 上真除可能更慢，且本 trace 的其它 kernel 已经用 `Reciprocal + Newton` 的路径；两种都可，关键是不要用未细化的 `Reciprocal` 直接算 sigmoid。

## 预防

- 在 310P 上选原语前，先跑一次“原语 vs torch”的 parity probe；不要凭 API 名字猜精度。
- 看到 sigmoid/LayerNorm 系统性偏 0.2–0.3%，先查 `Reciprocal` 是否未细化。
- 看到 sin/cos 相关误差 ~1e-7，且 golden 用 torch，先判断是不是“torch 自身近似”导致，不要盲目加 Taylor 阶数。
- adv Exp 的 `taylorExpandLevel` 不是“越高越对齐 torch”；默认用 0。

## 验证信号

来源：在 310P 上运行 `math_probe`（输入：exp 在 `[-20,3]`、trig 在 `[-20,20]`、recip/sqrt 在 `[0.5,4]`，各 4096 个随机值）。

- basic Exp / adv Exp L0：`max=0.000e+00 pct=0.0%`（来源平台：310p；证据等级：tool_observed）。
- adv Exp L1–L4：max 5.26 / 1.59 / 0.375 / 0.0721，pct 99.9/99.6/98.1/95.3%（来源平台：310p；证据等级：tool_observed）。
- adv Sin：`max 6.855e-07 mean 1.463e-07`；adv Cos：`max 4.292e-06 mean 3.458e-07`（来源平台：310p；证据等级：tool_observed）。
- basic Reciprocal：`max 4.773e-03 mean 5.797e-04 relmax 2.82e-03`（来源平台：310p；证据等级：tool_observed）。
- basic Sqrt / Ln：`max=0.000e+00 pct=0.0%`（来源平台：310p；证据等级：tool_observed）。
- 进一步测 torch 自身 vs fp64：`torch.sin max 6.936e-07 mean 1.448e-07`、`torch.cos max 4.446e-06 mean 3.290e-07`（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只测了 fp32 输入；half/bf16 的 `Exp/Ln/Reciprocal` 支持与精度未逐项验证（例如 `Exp` 的 basic 版本对 half 的支持是另一套 `SupportType`）。
- 输入范围只覆盖 exp `[-20,3]`、trig `[-20,20]`、recip/sqrt `[0.5,4]`；极端值/denormal/Inf/NaN 未验证。
- 平台版本相关：CANN 9.0.0 的 adv Exp 等级行为、Reciprocal 近似误差可能在其他版本变化。
- Sin/Cos 的“精确舍入”是相对 fp64 的观测；不同角度的 ulp 分布未穷举。

### 未决项

1. 补测 half/bf16 的 Exp/Ln/Reciprocal/Sqrt 支持与误差。
2. 补测极端输入（0、denormal、±Inf、NaN）的行为。
3. 在不同 CANN 版本上复测 Reciprocal 的 2.8e-3 是否仍成立；如果平台改成精确 reciprocal，Newton 细化就可以去掉。
- 与 softmax 倒数乘卡的分工：本卡的 basic `Reciprocal` 是 vrec 快速近似（Newton 细化后 MERE 6.8e-4→5.2e-5）；[310P softmax 倒数乘卡](310p_softmax_reciprocal_multiply_semantics.md) 讲的是 softmax 末步的倒数乘法语义；两者是独立结论（倒数原语精度 ≠ softmax 必须用倒数乘），勿互相套用。

## 坏实践

- 用 adv Exp 的 Taylor L1–L4 去“提高与 torch 的对齐度”。
- 用未细化的 `Reciprocal` 算 sigmoid/LayerNorm。
- 因为 basic_api 没有 Sin/Cos 就断言 m200 没有三角函数（adv_api 有）。
- 把 Exp/Ln/Sqrt 当作精度差异的嫌疑人，而不先做 parity probe。

## 误诊

- 误诊为“Exp 不准导致 softmax 差”：probe 显示 Exp 与 torch 逐位一致；softmax 的差来自 vendor 的黑盒（见 precision-04）。
- 误诊为“adv Sin/Cos 更准所以能对齐 torch”：平台 Sin/Cos 确实更准，但 torch 是带误差的一方，逐位对齐无解。
- 误诊为“Reciprocal 与 Div 等价”：Reciprocal 是快速近似，直接用于 sigmoid 会系统偏 0.2–0.3%。

## 补充实例：Taylor Sin/Cos 误差 1e-5，改用平台三角函数

### 现象

`49_GlobalFilter` 修完逆变换矩阵几何（全网格 W）后，case 0 的数值已经“物理正确”，但 fp32 精度门仍不过：

```text
case  0 float32   x=[2, 49, 32] h=7 w=7 FAIL matched=0.7835 maxabs=1.417e-05 MERE=2.830e-04 viol=0
```

npubench-precision/v1 的 fp32 门要求 `matched_ratio >= 0.9`、`MERE < 2^-13 = 1.22e-4`；这里 MERE 2.8e-4 超了约 2.3 倍，maxabs 1.4e-5。误差不是随机噪声，而是**角度的平滑函数**：把 DFT 表 `Rre/Rim` 与 fp64 参考逐元素对比，最差的几个元素都落在同一批角度上（如 3.5904、2.6928），不同的 `(a,b,k1,k2)` 只要真实角度相同，device 输出的误差就相同（1.67e-6 或 8.78e-6）。这说明角度计算是对的，误差来自 `SinCosPoly` 的三角函数求值。

### 适用场景

- 工程形态：kernel 直调；在 310P 上用自研 kernel 生成 sin/cos 表（DFT、RoPE、位置编码等）。
- API 路径：`AscendC::Sin/Cos`（adv_api / highlevel `lib/math/sin.h`、`lib/math/cos.h`）vs 自写 Cody-Waite + Taylor 多项式。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0。
- 适用粒度：platform_wide（310P 的三角函数精度选择）。
- 路线优先级：recommended_fastpath（平台 Sin/Cos）；safety_fallback（自写多项式，需做误差评估）。
- 明确不适用/未验证场景：需要与 torch 的 sin/cos 逐位对齐的场景（平台 Sin/Cos 是精确舍入，torch 的三角函数自身有 ~1e-7 误差，见 precision 的 54 卡）。

### 根因

自写的 `SinCosPoly` 用 Cody-Waite 归约 + 19 阶 Taylor：

```cpp
// 角度归约 k = round(ang/2π)
// r = ang - k*6.28125 - k*0.0019353071795864769
// 然后在 r ∈ [-π,π] 上算 19 阶 Taylor
```

在 `|r|→π` 时，Taylor 的截断/系数舍入误差会被放大到约 `1e-5` 相对（实测表误差 1.67e-6，DFT 输出误差 1.4e-5）。这个量级对 fp32 门（rel 1.22e-4、MERE 1.22e-4）太大。

更关键的是：**dav-m200 的 basic_api 向量数学没有 Sin/Cos**（之前据此认为“m200 没有三角函数”），但 **adv_api / highlevel_api 的 `lib/math/sin.h`、`lib/math/cos.h` 明确支持 `__NPU_ARCH__ == 2002`，并有 c310 专用实现**。官方实现内部把角度归一化到 `[-π/2, π/2]`，精度接近精确舍入；本 trace 的 probe 实测：`adv Sin vs torch max 6.855e-7`、`adv Cos vs torch max 4.292e-6`，而 `torch sin vs fp64 max 6.936e-7`、`torch cos vs fp64 max 4.446e-6`——也就是说平台 Sin/Cos 基本是精确舍入，torch 的三角函数才是带误差的一方。

### 解决配方

before（自写 Taylor，表误差 ~1.67e-6）：

```cpp
__aicore__ inline void SinCosPoly(const LocalTensor<float> &sn, const LocalTensor<float> &cs,
                                  const LocalTensor<float> &ang, const LocalTensor<float> &t1,
                                  const LocalTensor<float> &t2, const LocalTensor<int32_t> &i1,
                                  int32_t n)
{
    Muls(t1, ang, 0.15915494309189535f, n);
    PipeBarrier<PIPE_ALL>;
    Cast(i1, t1, RoundMode::CAST_RINT, n);
    ...
    // Cody-Waite + 19 阶 Taylor
}
```

after（平台 Sin/Cos，表误差 8.0e-8）：

```cpp
#include "lib/math/sin.h"
#include "lib/math/cos.h"

__aicore__ inline void SinCosPoly(const LocalTensor<float> &sn, const LocalTensor<float> &cs,
                                  const LocalTensor<float> &ang, const LocalTensor<float> &t1,
                                  const LocalTensor<float> &t2, const LocalTensor<int32_t> &i1,
                                  int32_t n)
{
    (void)t1;
    (void)t2;
    (void)i1;
    // platform basic-math Sin/Cos: internally normalise to [-pi/2, pi/2] and
    // round like an exact libm (measured ~1e-7 rel on dav-m200, versus ~1e-5
    // for a Taylor series evaluated at |r| -> pi).
    AscendC::Sin(sn, ang, n);
    AscendC::Cos(cs, ang, n);
    PipeBarrier<PIPE_ALL>;
}
```

要点：
- `Sin/Cos` 在 `lib/math/`（highlevel_api）里，不在 `basic_api` 的向量数学里；`#include "lib/math/sin.h"`、`"lib/math/cos.h"` 即可；
- 输入角度可以保持在 `[0,4π)`（整数取模后的范围），平台实现会自己归一化；
- 精度从表误差 1.67e-6 降到 8.0e-8（20 倍），DFT 输出的 fp32 MERE 从 2.8e-4 降到 6.5e-6。

### 设计决策

- 选择平台 `Sin/Cos` 而不是继续加 Taylor 阶数：19 阶已经接近 fp32 的表示极限，继续加阶数收益有限；平台实现是 c310 专用、精度接近精确舍入。
- 保留整数相位取模（`a*k1 mod h`、`b*k2 mod w`）：这解决的是“大角度相位的 fp32 表示误差”，与三角函数求值是两件事；两者都做了之后表误差才到 8e-8。
- 没有用 `adv Exp` 的 Taylor 等级来替代：`Exp` 的 basic 版本已经与 torch 逐位一致（见 precision 的 adv_api parity 卡），不需要 Taylor。

### 预防

- 在 310P 上需要 sin/cos 时，先找 `lib/math/sin.h` / `cos.h`，不要因为 basic_api 没有就自己写 Taylor。
- 自写多项式要测“最差角度”的误差（`|r|→π`、大角度归约边界），不要只测小角度。
- DFT/RoPE 表的误差要按“角度 → 表值 → 输出”逐段量化；只看最终 MERE 很难判断是角度还是三角函数。

### 验证信号

来源：在 310P 上运行 `49_GlobalFilter` 的 DFT 表对拍与官方 precision runner。

- 自写 Taylor：表误差 `Rre max 1.67e-6`、`Rim max 8.78e-6`；case 0 `matched 0.7835 maxabs 1.417e-05 MERE 2.830e-04`（来源平台：310p；证据等级：tool_observed）。
- 平台 `Sin/Cos`：`Rim max 9.652e-08`，`Rre` 最差 `8.00e-08`（从 1.67e-6 降 20 倍）；case 0 `matched 0.9955 maxabs 1.900e-07 MERE 6.535e-06`，4/4 PASS（来源平台：310p；证据等级：tool_observed）。
- 最终 50 例全量 `TOTAL 50/50 PASS` 连续三次（来源平台：310p；证据等级：tool_observed）。
- 平台三角函数 parity probe：`adv Sin vs torch max 6.855e-7 mean 1.463e-7`、`adv Cos vs torch max 4.292e-6 mean 3.458e-7`；`torch sin vs fp64 max 6.936e-7 mean 1.448e-7`、`torch cos vs fp64 max 4.446e-6 mean 3.290e-7`（来源平台：310p；证据等级：tool_observed）。

### 失效边界

- 平台 `Sin/Cos` 是“精确舍入”的一侧；如果 golden 用的是 torch 的 `sin/cos`（自身有 ~1e-7 误差），两者不会逐位一致，只能做到“更接近真值”（见 precision 的 54 RoPE 卡）。
- 输入是 fp32；fp16/bf16 的三角函数未验证。
- 角度范围超出 `[0,4π)` 或极大值时，平台的内部归一化行为未验证；本 trace 先用整数取模把角度压到 `[0,4π)`。
- 未验证其他 CANN 版本是否同样提供 `__NPU_ARCH__ == 2002` 的 `Sin/Cos`。

#### 未决项

1. 量化平台 `Sin/Cos` 与 torch `sin/cos` 的逐位差异分布，判断在哪些角度会翻转 fp16 舍入（与 54 的 RoPE 问题相关）。
2. 验证 `Sin/Cos` 在 `[0,4π)` 之外的输入范围与极端值。
3. 检查其他算子（54 的 RoPE）是否也应改用平台 `Sin/Cos`；本 trace 中 54 改后仍有 torch 近似误差，需要单独评估。

### 坏实践

- 因为 basic_api 没有 Sin/Cos 就断言“m200 没有三角函数”，自己写 Taylor。
- 只测小角度/单一角度的 sin/cos 误差。
- 把 Taylor 的 19 阶当作“已经足够准”，不测 `|r|→π` 的放大。

### 误诊

- 误诊为“角度取模不够准”：做整数相位取模后 MERE 只从 2.83e-4 变到 2.61e-4，几乎没有改善；真正的主因是三角函数求值。
- 误诊为“hi/lo 三分块误差”：三分块的 `lo·lo` 残差约 5e-7，远小于 1.4e-5。
- 误诊为“m200 不支持 Sin/Cos”：只查了 basic_api；adv_api/highlevel `lib/math/` 有 c310 专用实现。

## 补充实例：RoPE 与 torch sin/cos 的 1e-7 黑盒差无法消除

### 现象

`54_OptimizedFlashAttention` 在 310P 上全 fp32（50 个 case），精度结果 34/50；16 个失败全部是 `use_rope=True`，每例只有 2–1821 个元素超出 `max_error_cap`，大部分元素逐位一致：

```text
case 24 FAIL matched=0.9997 maxabs=1.663e-03 MERE=2.315e-07 viol=2
case 48 FAIL matched=0.9817 maxabs=2.005e-03 MERE=2.360e-05 viol=1821
case 49 FAIL matched=0.9999 maxabs=2.213e-03 MERE=1.145e-07 viol=145
SUMMARY 34/50 PASS
```

先按常规思路改 RoPE 的角度归约与多项式：加 Cody-Waite 把 `2π` 拆成 `6.28125 + 0.001935307...`，并检查 `Mul` 与 `Muls` 的用法；改完后 4 个 rope case 仍然 `SUMMARY 0/4 PASS`，case 24 仍是 `viol=2`。也就是说，误差不是“角度归约不够准”造成的。

### 适用场景

- 工程形态：kernel 直调；在 310P 上实现 RoPE（旋转位置编码）或任何需要与 `torch.sin/cos` 对齐的三角函数。
- API 路径：`lib/math/sin.h` / `cos.h` 的 `AscendC::Sin/Cos` vs 自写 Cody-Waite + Taylor；golden 侧的 `torch.sin/cos`（device）。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0，torch_npu 2.9。
- 适用粒度：platform_wide。
- 路线优先级：banned（试图逐位复现 torch 三角函数）；safety_fallback（用平台 Sin/Cos + 记录 cap 边界差异）。
- 明确不适用/未验证场景：golden 真值是 CPU fp32/fp64 的场景（此时“更准”是对的，见 precision-02）；其他平台未验证。

### 根因

用 1M 个 `[-20,20]` 的随机角度测 torch_npu 的 device `torch.sin/cos` 与 CPU fp64 的差：

```text
vendor torch.sin: max|cpu64|=6.936e-07 mean=1.448e-07
vendor torch.cos: max|cpu64|=4.446e-06 mean=3.290e-07
```

再用同一批角度测平台 adv `Sin/Cos` 与 torch 的差：

```text
adv Sin vs torch: max=6.855e-07 mean=1.463e-07 pct=81.5%
adv Cos vs torch: max=4.292e-06 mean=3.458e-07 pct=85.4%
```

两组数值几乎相同（`adv Sin vs torch` 的 max/mean ≈ `torch vs fp64` 的 max/mean）。这说明：**平台 adv Sin/Cos 基本是精确舍入，torch 的 sin/cos 才是带 ~1e-7/4e-6 误差的一方**。golden 的 RoPE 用的是 `torch.cos/sin` 生成的频率表，因此：

- 用更准的平台 Sin/Cos：与 golden 的差 ≈ torch 自身的误差（6.9e-7/4.3e-6），无法消除；
- 用自写 Taylor：除非精确复刻 torch 的查表/多项式/归约，否则也会差 ~1e-7；
- 这个 ~1e-7 的角度误差经过 RoPE 的乘加后，在 fp16 舍入边界上偶尔翻转 1 个 ulp，表现为“每例只有几个到几千个元素超 cap”。

### 解决配方（负结果：不要继续追）

不推荐的路线（本 trace 已尝试）：
- 增加 Taylor 阶数/改 Cody-Waite：角度归约已经不是主因；
- 改用平台 adv Sin/Cos：它更准，但 torch 是“不精确”的一方，逐位对齐仍无解；
- 用 fp64/更精确的 sin/cos：会与 torch 的误差方向相反，cap 违反数不一定减少。

可接受的处置：
1. 用平台 adv `Sin/Cos` 生成 RoPE 表（代码更简单、精度更高），接受与 device golden 的 ~1e-7 差；
2. 在精度门按“已归类的非缺陷小差异（golden 三角函数自身近似）”记录，走条件接受通道（需要 owner 裁决），不要改 golden/放宽容差；
3. 如果必须 50/50，唯一理论路径是逆向 torch 的 sin/cos 实现（查表步长、多项式系数、范围归约），本 trace 判断投入产出比不可接受，未做。

### 设计决策

- 选择平台 `Sin/Cos` 而不是继续加 Taylor：平台实现更准且代码更短；既然逐位对齐不可行，就选“更接近真值”的一侧。
- 没有把 RoPE 表在 host 侧用 torch 算好再拷进 device：这会把“核心数学”放到 host 的 torch 里，违反“核心语义必须自研”的硬门；RoPE 必须在自研 kernel 内计算。
- 没有把 16 个 rope case 标成“环境问题/已知问题”放行：这属于测试侧放松，不能作为正知识；只能按条件接受通道记录。

### 预防

- 在 310P 上做 RoPE 前，先测 golden 的 `torch.sin/cos` 与 fp64 的差；如果是 ~1e-7 量级，直接预期“无法逐位对齐”，不要在设计上承诺 50/50。
- 对拍 RoPE 时，把“角度表误差”“RoPE 乘加后的 fp16 舍入翻转”分开统计；不要只看最终 cap 违反数。
- 如果精度门要求 50/50，优先确认 golden 是否可以用 CPU fp64 真值；若不能，提前和 owner 确认条件接受标准。

### 验证信号

来源：在 310P 上测 torch_npu 的 sin/cos 与 CPU fp64、平台 adv Sin/Cos 与 torch 的差；并在 `54_OptimizedFlashAttention` 上跑官方 precision runner。

- `vendor torch.sin: max|cpu64|=6.936e-07 mean=1.448e-07`；`vendor torch.cos: max|cpu64|=4.446e-06 mean=3.290e-07`（来源平台：310p；证据等级：tool_observed）。
- `adv Sin vs torch: max=6.855e-07 mean=1.463e-07`；`adv Cos vs torch: max=4.292e-06 mean=3.458e-07`（来源平台：310p；证据等级：tool_observed）。
- 54 的 rope case 在 Cody-Waite 修正后：case 24 `FAIL matched=0.9997 maxabs=1.663e-03 MERE=2.315e-07 viol=2`，4 例 `SUMMARY 0/4 PASS`（来源平台：310p；证据等级：tool_observed）。
- 54 全量：`SUMMARY 34/50 PASS`，失败全部为 `use_rope=True`（来源平台：310p；证据等级：tool_observed）。

### 失效边界

- 本卡的“无法对齐”只针对 device golden 的 `torch.sin/cos`；如果 golden 改成 CPU fp64 真值，平台 Sin/Cos 会显著更接近真值（49 的 DFT 就是这种情况，见 precision-02）。
- 只验证了 `[-20,20]` 的角度范围；RoPE 的频率表通常角度更大/更小，但误差量级应类似，未穷举。
- 未验证其他 torch_npu/CANN 版本的 sin/cos 实现是否变化；如果 vendor 改成精确舍入，本卡的结论会反转。

#### 未决项

1. 尝试用受控角度 dump torch_npu sin/cos 的内部实现（是否能从 aclnn kernel 名/参数推断查表/多项式），评估复刻可行性。
2. 统计 16 个 rope case 的 cap 违反元素是否集中在特定角度/频率，判断是否有“避开边界”的等价实现（例如换一种角度归约顺序）。
3. 与 owner 确认条件接受通道对“golden 三角函数近似”的归类标准。

### 坏实践

- 在 golden 用 device torch.sin/cos 时，承诺 RoPE 能 50/50。
- 用放宽容差/改 golden/删 rope case 的方式过门。
- 把“平台 Sin/Cos 更准”当作“能对齐 torch”的理由。

### 误诊

- 误诊为“角度归约不够准”：Cody-Waite 修完后 cap 违反数没有实质变化。
- 误诊为“我的 Taylor 阶数不够”：平台精确舍入的 Sin/Cos 与 torch 仍差 6.9e-7/4.3e-6，说明差在 torch 侧。
- 误诊为“fp16 舍入策略错”：大多数元素逐位一致，只有少量 cap 边界翻转，符合 1 ulp 角度误差传播。
