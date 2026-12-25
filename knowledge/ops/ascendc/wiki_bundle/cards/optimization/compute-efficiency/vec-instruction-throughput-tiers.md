---
title: 向量指令吞吐相差约 16 倍：fp32 除以标量改乘倒数，消费方含取整比较时保留 Divs
summary: SIMD kernel 比预期慢，每行内层循环里有除法、开方或很多 PipeBarrier<PIPE_V>。fp32 向量指令吞吐从 Muls 的每周期 8 到 16 个元素到向量除法的 0.5 到 1 个。先数每行里贵指令的条数；fp32 下除以标量改写成乘倒数精度安全（相差至多 1 ULP），但结果要进取整、比较或近等相减的支路保留 Divs。
use_when:
  - 归一化写成 Divs(x, rms)，或逐元素除以同一个标量
  - 归约、归一化这类每行都要执行的短循环成了热点
  - N 不超过 256 的短行循环里，每行都有好几次 PipeBarrier<PIPE_V>
  - 改成 Muls 后个别用例精度失败，结果要进 floor、比较或相近数相减
platforms: [950]
exec_model: [simd]
scope: [kernel]
tags: [domain/compute-vector, domain/precision, symptom/perf-regression, mechanism/instruction-throughput, api/Muls, api/Divs, api/Div, api/PipeBarrier]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/ol_257_davinci_vec_throughput_tiers.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ol_256_divs_to_muls_fp32_precision_safe.md
---

# 向量指令吞吐相差约 16 倍：fp32 除以标量改乘倒数，消费方含取整比较时保留 Divs

## 适用条件

- 用 SIMD 基础 API 或 C API 写的向量 kernel，逐行处理，每行的指令组织相同。
- 吞吐分级与改写收益来自 Ascend 950（Ascend950PR_957b，CANN 9.0.0）上的 A/B 实测，单次观测，是近似值。指令之间的快慢排序可以参考，具体倍数在其他平台和 shape 下要重新测。
- 除以标量改乘倒数只适用于 kernel 内部计算为 fp32 的场景；fp16、bf16 的边界见要点。

## 要点

**吞吐分级。**

| 档位 | 指令 | 约每周期元素数 | 每行建议 |
| --- | --- | --- | --- |
| 最快 | `Muls(vec, scalar)` | 8 到 16 | 尽量用 |
| 常规 | `Add`、`Mul`、`Sub`、`Cast` | 4 到 8 | 正常的向量计算 |
| 中等 | `Abs`、`Max`、`Min`、`Relu` | 2 到 4 | 可以接受 |
| 贵 | `Divs(vec, scalar)`、`Sqrt` | 1 到 2 | 不超过一次 |
| 最贵 | `Div(vec, vec)` | 0.5 到 1 | 性能路径里避免 |
| 固定开销 | `PipeBarrier<PIPE_V>` | 约 10 到 50 周期排空 | N 不超过 256 时不超过 5 次 |

**先数再改。** 数每行里贵档和最贵档指令的条数，超过一次就找改写的机会；数每行 `PipeBarrier<PIPE_V>` 的次数，短行超过 5 次就去查同步写法。

**除以标量改成乘倒数（fp32）。** 归一化里的 `Divs(x, rms)` 换成 `Muls(x, 1/rms)`，倒数在标量上算一次：

```cpp
// 改写前：N=256 时约 400 到 800 周期
Divs(work, work, rms, N);
PipeBarrier<PIPE_V>();
Div(work, work, scaleFp32, N);

// 改写后：N=256 时约 16 到 32 周期
float invRms = 1.0f / rms;
Muls(work, work, invRms, N);
```

fp32 下这是精度安全的替换：a/b 与 a*(1/b) 各自只舍入一次，两个序列相差至多 1 ULP，倒数的标量除法不占向量管线。归一化（x 除以 rms）和求模长的 `Sqrt` 是这类贵指令最常见的来源，能用倒数和乘法替代的都替代掉。fp16、bf16 内部计算不适用：1/b 丢掉 13 位以上尾数，a*(1/b) 与 a/b 有真实偏差，保留 Divs。

**失效边界：消费方不连续时保留 Divs。** 至多 1 ULP 的界只对孤立变换成立。结果要进 floor、ceil、round、比较，或进近等数相减（如 y_ratio = in_y - floor(in_y)）时，1 ULP 的输入在整数边界翻转会把小数部分改变约 1.0。实测一个 fp32 的 crop_and_resize kernel 照"一律改写"的规则执行后恰好一个用例失败（matched_ratio 0.9831 < 0.99），该支路退回 Divs 后恢复 50/50 通过。动手前先追一遍结果的消费方，出现取整、比较或近等相减的支路保留 Divs；拿不准时第一版先用 Divs，改写放在精度回归后面逐支路推进。

## 验证与边界

- 分级表来自 add_rms_norm_quant 与 selective_scan 前向两处调优的 A/B（Ascend 950），单次观测。
- Divs 改 Muls 的收益来自 add_rms_norm_quant 的前后对照（Ascend950PR_957b，CANN 9.0.0，196 个用例）：geo_mean 0.47 到 0.91，arith_mean 0.50 到 1.04；精度 196/196 通过（改写前 194/196），x_out 对 CPU fp64 真值的最大偏差不超过 fp32 1 ULP；该项改写贡献了整体 1.94 倍提速中约 45%。
- 消费方失效边界的反例来自 crop_and_resize 的实测（单用例失败、退回后恢复）；其余"消费方含分支跳变"的场景（分段查表、边界裁剪等）按同理推断，未逐一实测。
- RegBase 写法里，链式的向量指令之间不需要逐条插屏障，这条卡针对 SIMD 的手动同步写法。

## 来源与关联

- 来源：ol_257_davinci_vec_throughput_tiers.md（`ops/ascendc/runbooks/performance/`），支持吞吐分级表与每行指令计数规则；ol_256_divs_to_muls_fp32_precision_safe.md（`ops/ascendc/optimizations/`），支持 fp32 精度安全论证、消费方失效边界与前后对照数据。
- 逐元素标量循环改向量指令的边界见[逐元素标量循环改向量指令](../../implementation/compute/scalar-loops-vector-ops.md)；代数等价的改写改变 inf 与 NaN 传播的同类问题见[代数等价的改写改变 inf、NaN 的传播](../../precision/special-values/inf-nan-rewritten-formulas.md)。
