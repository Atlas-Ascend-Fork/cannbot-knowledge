---
title: Reciprocal 是低精度查表近似：倒数与 Tanh 原语的精度地板及改写
summary: AscendC::Reciprocal 在 a2 实测相对误差约 1e-3，用在 sigmoid 最后一步会让全部元素偏差约 0.0018 而整体 mismatch，换成铺 1.0 再 Div 后逐位通过。Tanh 原语在 fp32 上有小值精度地板，x 约 1.7e-4 时偏差上千 ULP，950 与 a3 同模式；官方 GELU 用 sigmoid 形式的 Exp 加 Div 改写而不调 Tanh 原语。
use_when:
  - 比对报 Mismatch count 等于元素总数，Max diff 约 0.0018，前置 Muls、Exp 步骤没改过
  - kernel 里最后一步倒数写的是 AscendC::Reciprocal
  - fp32 激活算子 mare 稳定超阈，输入含 1e-4 量级小值，链上有 AscendC::Tanh
  - GELU、SiLU 类算子想对齐 CANN 内置实现的数值行为
platforms: [950, a3, a2]
exec_model: [simd]
scope: [kernel]
tags: [domain/precision, domain/compute-vector, symptom/precision-mismatch, mechanism/cancellation, mechanism/platform-capability, technique/ab-compare, api/Reciprocal, api/Div, api/Duplicate, api/Tanh, api/Exp]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/reciprocal_sigmoid.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/p_p88_hand_rolled_transcendental_via_cephes_form_range.md
---

# Reciprocal 是低精度查表近似：倒数与 Tanh 原语的精度地板及改写

## 适用条件

- 元素级 kernel 用 AscendC::Reciprocal 求倒数、或用 AscendC::Tanh、Sigmoid 原语实现激活函数，精度比对失败或需要对齐 CANN 内置实现数值行为时。
- Reciprocal 的低精度实测来自 a2（dav-2201 / Atlas A2 910B3，CANN 9.1.0）的 sigmoid_custom 直调算子；Tanh、Sigmoid 原语的精度地板来自 950（Ascend950PR）与 a3（Ascend910 V220）两个平台的隔离原语测量，跨芯片族同模式。
- 不覆盖极值输入下 Exp 自身的精度问题；Reciprocal 与 Div 的性能对比没有实测数据，性能结论不在这张卡里。

## 要点

**Reciprocal 当高精度倒数用，全部元素一起失败。** 判别签名：Mismatch count 等于元素总数，Max diff 落在 1e-3 量级（实测 0.0017892718315124512），输入为常数时每元素偏差恒定，前置的 Muls、Exp、Adds 步骤没有改动。这是 Reciprocal 查表近似的相对误差约 1e-3 的直接表现：tmp = 1 + exp(-5.5) = 1.00408677 时，偏差 0.00179 对 0.99593 约 0.18%。

单点归因只动最后一步，把 Reciprocal 换成铺 1.0 再 Div，重编重跑：

```cpp
// 高精度倒数：先铺 1.0，再做向量除
AscendC::Duplicate(ones, 1.0f, count);
AscendC::Div(yLocal, ones, tmp, count);
```

Max diff 从约 0.00179 降到 0.0，归因即成立；没降说明误差在别处。

**Tanh 原语有小值精度地板。** 隔离原语实测 Tanh 的 fp32 结果呈双峰：|x| ≥ 0.1 时是干净的 2 ULP（a3 上最大 4 ULP），x 落进小值区急剧恶化，x 约 1.7e-4 时偏差 1599 ULP、x=1e-7 时偏差约 270 万 ULP。成因是多项式在零附近不保持 tanh(x) ≈ x。950 与 a3 同模式，属芯片族问题。这条地板对调度敏感，同一 kernel 改 tile 大小就会把小值路径暴露成回归（实测从 50/50 掉到 44/50）。Sigmoid 原语的 fp32 结果实测为一致的 2 ULP；按原语分级素材，AscendC Sigmoid 原语被标为 fp16 级精度，Tanh 标为 fp32 级但上限 1 ULP。

**改写用公开数值算法的公式，不用原语。** sigmoid(y) = 1/(1+exp(-y)) 用 Exp 加显式除法实现；大 |y| 的 tanh 用 `tanh(y) = 1 - 2/(exp(2y) + 1)`，消除饱和带 (1+tanh(y)) 的相近数相减。CANN 自己的 arch35 GELU kernel 就不调用 Tanh 原语，而是写成 `x / (1 + exp(-1.5957691·0.044715·(x/0.044715 + x³)))`，只用 Mul、Axpy、Muls、Exp、Adds、Div；fp16/bf16 路径先把输入升到 fp32 跑同一张 DAG，再用 CAST_MODE_RINT 回落。纯算术加 Exp 的实现还顺带消除了超越函数原语带来的运行间不确定性。反例边界：原语本身已达标时不要改写，Exp 自身精度已达标，用公式重推一遍反而引入误差。

## 验证与边界

- a2 实测：Reciprocal 换 Duplicate 加 Div 后 Max diff 0.00179 到 0.0，PyTorch 通路 4/4 通过。用例只覆盖 x=5.5 固定值与随机、零、负值四种，极值输入下 Exp 可能成为新的误差瓶颈，单点归因的前提（前置步骤高精度）不成立时重新排查。
- Tanh 小值双峰来自 950 与 a3 的隔离原语测量（fp32 输入）；多项式不保持 tanh(x) ≈ x 的解释属分析推断。GELU 写法读自 CANN arch35 vendor 源码，属源码证据而非上板测量。
- Reciprocal 的查表实现细节与官方承诺的误差界未查上游文档，归因依据是替换前后的 Max diff 对比，属间接证据。
- 两份素材对 Reciprocal 的定位矛盾：一份把它列入可用的 fp32 级原语，a2 实测却是约 1e-3 相对误差。以实测为准，构建高精度链路时用铺 1.0 加 Div。
- Div 相对 Reciprocal 的性能代价未测；性能敏感且能容忍 1e-3 级相对误差时，保留 Reciprocal 前先自行测量。a2 上 Div 高精度的结论推断可迁移到 950 与 a3，未上板复核。

## 来源与关联

- 来源：reciprocal_sigmoid.md（`ops/ascendc/runbooks/precision/`），支持 Reciprocal 低精度签名、Duplicate 加 Div 的归因探针与修复实测；p_p88_hand_rolled_transcendental_via_cephes_form_range.md（`ops/ascendc/optimizations/`），支持 Tanh 小值双峰地板、Sigmoid 原语分级、Cephes 形式改写与 vendor GELU 的 sigmoid 形式写法。
- fp16/bf16 升 fp32 计算再回退的链路见 [半精度算子升 fp32 计算再回退](../conversion-and-rounding/low-prec-chain-fp32.md)。
- Div 属贵档向量指令，吞吐分级见 [向量指令吞吐分级与除法改写](../../optimization/compute-efficiency/vec-instruction-throughput-tiers.md)。
- Exp 的溢出与 subnormal 边界见 [3510 上 Exp 的 subnormal 清零与溢出](exp-overflow-ftz-clamp.md)。
