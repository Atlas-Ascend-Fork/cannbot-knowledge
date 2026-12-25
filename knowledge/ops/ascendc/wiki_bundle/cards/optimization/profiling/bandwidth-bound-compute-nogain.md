---
title: 带宽受限的 kernel 优化计算链没有收益：先做纯拷贝对照
summary: 已达带宽上限的访存主导 kernel，精简计算链不涨带宽。实测把两分支 sigmoid（2 Exp + 2 Div）重写为单 Exp 链、计算量约减半后，带宽只有改前的 1.003x；纯拷贝变体也只快约 7.4%，计算被 MTE 搬运完全隐藏。动手前用同 tiling 的纯拷贝变体判瓶颈侧，计算版达到纯拷贝上界九成就直接投搬运方向。
use_when:
  - 带宽验收不达标，怀疑计算链太重（如 sigmoid 用了 2 Exp 加 2 Div）准备精简
  - 计算链精简后精度全过、带宽复测与改前几乎一样
  - 双缓冲 tile 循环里计算量明显减半却不涨带宽
  - 想知道计算被搬运隐藏到什么程度才算计算链优化无用
platforms: [950]
exec_model: [simd, regbase]
scope: [kernel]
tags: [domain/profiling, domain/data-movement, mechanism/bandwidth-bound, mechanism/double-buffer, technique/ab-compare]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/bandwidth_bound_compute_optimization_no_gain.md
---

# 带宽受限的 kernel 优化计算链没有收益：先做纯拷贝对照

## 适用条件

- 访存主导（elementwise、读写比固定如 2R+1W）的 kernel 带宽验收不达标，在投计算链还是投搬运之间做决定时用这张卡。
- 实测平台：Ascend 950PR（56 AIV）加 CANN 9.1.0，RegBase VF 链（`__simd_vf__` 与 `asc_vf_call`）的 softplus_v2_grad。max(MTE 搬运时间, V 计算时间) 的机制对任何双缓冲 tile 循环成立，SIMD 写法按机制推断适用。
- 不覆盖计算受限的 kernel：超越函数密集、读写比低、UB 重用高的场景里计算链精简有真实收益。Cube/MIX 通路未验证。

## 要点

**先判瓶颈侧，再决定投哪里。** 同 tiling、同核数、同搬运量的纯拷贝变体（把计算函数体替换成零计算）与计算版成对对比：

| 对比结果 | 结论 | 动作 |
| --- | --- | --- |
| 纯拷贝只快几个百分点（实测约 7.4%，计算版为纯拷贝上界的 92.6%） | 计算被搬运完全隐藏 | 计算链精简不会涨带宽，转搬运方向：tile 大小、队列深度、核数、访存模式 |
| 纯拷贝明显更快 | 计算是瓶颈的一部分 | 计算链精简才有收益 |

五分钟的纯拷贝对照就能定论。反过来先重写再复测，会白走一轮改代码、修编译错、跑精度、测带宽。

**机制。** 双缓冲下每 tile 总时间约等于 max(MTE 搬运时间, V 计算时间)，两流水重叠。读写比固定的搬运量是下界（实测例 201326592 字节）；原计算链虽比精简后重约一倍，仍在 MTE 时间之内，总时间由 MTE 决定。把 V 从"MTE 的 x%"压到"MTE 的 x/2"，max 不变，带宽不变。与纯拷贝剩余的 7.4% 差距来自计算与搬运的少量串行段，与计算量无关。

**实测对照数字。** softplus_v2_grad 的两分支稳定 sigmoid（`sig_pos = 1/(1+exp(-z))`、`sig_neg = exp(z)/(1+exp(z))`，2 Exp + 2 Div 加多次 Mins/Adds）重写成单 Exp 链（`e = exp(-|z|)`，`s = 1/(1+e)`，`Select(z>=0, s, 1-s)`，1 Exp + 1 Div + 1 Sub + 1 Min）后：L1 [4096,4096] fp32 device-only 带宽优化后/优化前约 1.003x，噪声级；全量 ST 25/25 通过。单 Exp 链的数值设计是健全的（exp 参数经 `Min(-z, z)` 恒不大于 0，无溢出），值得保留，被证伪的只是"用它换带宽"的预期。

**报告收益要同口径。** 带宽对比给同口径 before/after 数字，实测例的口径是 kernel-only 计时、iters=30、同设备；正负 0.3% 的测量波动不报成收益。

## 验证与边界

- 实测：Ascend950PR 加 CANN 9.1.0，softplus_v2_grad（2R+1W，56 核，双缓冲 tile-loop）。单 Exp 链相对两分支链带宽 1.003x；纯拷贝变体相对计算版快约 7.4%。
- 结论只对带宽受限成立。把 tile、队列深度、核数改到搬运更快后，纯拷贝上界抬升，计算链可能重新成为瓶颈，要重新判别。
- 本例计算链是 1 Exp + 1 Div 级别；更重的计算链（多级超越函数、fp32 长链）在同样 tiling 下可能本来就 V 大于 MTE（计算受限），不适用这里的结论。
- fp16 路径（含 cast）同样被搬运隐藏，推断可迁移，未实测。
- 纯拷贝变体只用来判瓶颈侧，不进交付物；对比前确认两个变体的计时口径一致。

## 来源与关联

- 来源：bandwidth_bound_compute_optimization_no_gain.md（`ops/ascendc/runbooks/performance/`），支持无收益的实测数字、max(MTE, V) 机制与纯拷贝判别法。
- 动手前先看流水占比、分清发射开销与带宽受限的探针见[流水占比高不代表瓶颈](pipe-ratio-not-bottleneck.md)。
- 纯拷贝对照判带宽达标的口径细节与峰值来源见[带宽口径：利用率字段差十倍、L2 工作集假象](bandwidth-metrics-caliber.md)。
