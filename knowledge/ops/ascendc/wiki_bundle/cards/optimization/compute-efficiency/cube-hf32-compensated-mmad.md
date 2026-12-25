---
title: Cube fp32 累加的 MAC 提速选型：窄尾数切 HF32 模式，真 fp32 拆 hi 和 lo 补偿
summary: aic_mac 贴顶时先判操作数来源链：取值全部来自 fp16 或 bf16 cast、有效尾数不超过 11 位，就切 HF32 操作数模式，MAC 走半精度档、L0C 逐位不变，实测约 1.6 到 2.1 倍；输入确实是 fp32 就拆 hi 与 lo 两个窄面板，每 K 块发 3 条 Mmad 补偿，分解须在核内做。两条路线互斥。
use_when:
  - fp32 case 的每 FLOP 速率只有同 shape 窄 dtype 的九分之一，字节比却只差 2 倍
  - aic_mac 流水贴顶，tiling 与流水类手段已经用尽
  - fp32 输入想直接切 HF32，拿不准尾数会不会丢精度
  - 想在 host 侧先 cast 再喂 Cube 做拆分，不知道会不会踩 MTE 故障
platforms: [950]
exec_model: [cube]
scope: [kernel, host]
tags: [domain/compute-cube, domain/precision, symptom/perf-regression, mechanism/instruction-throughput, mechanism/accumulator-precision, api/Mmad]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/cv_950/hf32_operand_mode_exact_mantissa.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/cv_950/hi_lo_split_compensated_narrow_mmad.md
---

# Cube fp32 累加的 MAC 提速选型：窄尾数切 HF32 模式，真 fp32 拆 hi 和 lo 补偿

## 适用条件

- Cube 矩阵乘内核的 MAC 档位选型问题：fp32 累加、aic_mac 占比贴顶、tiling 与流水类手段已用尽。两条主路线在 Ascend 950（A5）上经四个算子实例实测；只分解 B 的变体在 950DT、CANN 9.1.0 上验证。
- 不覆盖搬运或时延受限的 case，收益会被其他流水封顶；任何需要改累加秩序的实现都不属于这两条路线。

## 要点

**先判操作数来源链，再选路线。** 两条路线互斥，不叠加：

| 操作数来源 | 路线 |
| --- | --- |
| 取值全部来自窄 dtype cast 链（host 预 cast 的权重、片上 cast 的激活），有效尾数不超过 11 位 | HF32 操作数模式，更便宜 |
| 输入确实是 fp32（24 位尾数），需要 fp32 精度 | hi/lo 拆分补偿 Mmad |

判定信号：fp32 case 的每 FLOP 速率约为同 shape 窄 dtype case 的 1/9（实测 3726us 对 419us），而字节/FLOP 只差 2 倍，排除带宽解释、定位到 Mmad 速率；串行链类手段吃满后 fp32 case 仍只有 1.06 到 1.10 倍，剩余时间是吞吐地板。

**路线一：HF32 操作数模式。** 矩阵乘单元对 fp32-regular 与 HF32 两档操作数提供不同 MAC 速率，实测约 2 倍；FP32 累加器与输出语义不变，差异只在乘加通路。HF32 尾数 10 位，fp16 是 1 符号加 5 指数加 10 尾数、bf16 是 1 符号加 8 指数加 7 尾数，操作数全部来自窄 dtype cast 时最坏有效尾数不超过 11 位，HF32 能精确表示，开启后乘积集合、fp32 累加顺序、L0C 布局与 Fixpipe 形态全部不变，只换 MAC 档位。四条红线：只对窄 dtype 实例化路径启用，fp32 路径零接触、门控写在编译期分支，证据面是 fp32 case 逐条零变化；核内多次切换模式须实测，实例裁决为合法且零代价；bias 的追加位靠 kPad = AlignUp(K+1, 32) 布局隔离，恒等式 kPad-32 <= K 成立，布局改版须复核；原始 fp32 数据直接上 HF32 会丢精度，禁用。实测两个实例 geomean 2.13 倍（大 K case 最高 2.73 倍）与 1.58 倍，精度 22/22 首过。

**路线二：hi/lo 拆分补偿 Mmad。** fp32 原生面板实测约 50 到 52 TF/s，2 字节原生面板 424 到 466 TF/s。分解按 Ozaki 式：hi = narrow(x)，lo = narrow(x - hi)，每 K 块发 3 条 Mmad（hi 乘 hi、hi 乘 lo、lo 乘 hi）累加进同一个 fp32 L0C，K 序与 cmatrixInitVal 首步语义不变；丢弃的 lo 乘 lo 项相对量级约 2^-18（bf16）到 2^-22（fp16）。Mmad 地板从 1 倍 fp32 速率变为 3 倍窄 dtype 速率（实测 432ns/k64-eq 对 1278ns）。四个红线：

- 精度判据按元素级正常值域，不按 MERE 或统计量，单点舍入任何模式都过不了；面板 dtype 用 fp16，bf16 面板残差约 2^-16|g| 过不了小值域绝对判据；上设备前先用 CPU 复刻 checker 仿真判活。
- 分解必须在核内完成（AIV 的 S 阶段产出 hi/lo 打包面板）：host 侧 cast 链在 C0 前会触发 arch35 的 MTE 边际故障，host 只做 at::zeros 预清零与打包布局。
- 累加语义不动：3 项累加进同一 fp32 L0C、K 序不变；L0 四面板打包超预算时改 baseK 档位或槽排布，不改累加秩序。
- 极小 case 付 3 次 launch 的序幕地板会净亏（实测一个 fp32 case 加 0.79us），按 case 规模门控走原路径。

实测 geomean 1.17 倍（fp32 case 1.92 到 3.77 倍，窄 dtype case 逐字节不变）与 1.11 倍，精度 28/28 与 23/23。精度不足按固定顺序回退：先补第 4 项 lo 乘 lo（误差约 2^-19，地板仍有 2.2 倍），再重排 L0 打包（baseK 64/32、面板对槽），最后退回核内拆分阶段；禁止放宽阈值或退回 fp32 native 面板。

**变体：只分解 B。** 反量化场景（B 由 INT8 权重、逐列 offset 与 scale 得到）不必拆 A：hi = fp16(B)、lo = fp16(B - fp32(hi))，两次 Mmad 写同一 fp32 L0C，首次初始化、第二次保留已有和；每块 16x16 的残差面板额外占 512B 加一次 Mmad。950DT、CANN 9.1.0 上固定 16x16 的 FP16 A 实测：漏掉残差面板时相消输入误差从 0.000149 涨到 1、靠近舍入边界的输入涨到 0.220743，补上后分别回到 0.000149 与 0.00009934；每种形态 256 个设备输出与 CPU 模拟逐位一致，九次运行面板值逐位匹配 CPU，单批发射平均时间在 10.3 到 11.1us 区间。

## 验证与边界

- 实测（Ascend 950，A5 裸机，CANN 版本来源未注明）：HF32 两实例 geomean 2.13 倍与 1.58 倍、精度 22/22 首过；hi/lo 两实例 geomean 1.17 倍与 1.11 倍、精度 28/28 与 23/23。只分解 B 的变体在 950DT、CANN 9.1.0 上验证，九次运行设备输出逐位匹配 CPU。
- 推断：约 2 倍的 MAC 档位差与约 9 倍的 fp32 面板速率罚金是该后端的具体事实，换平台或版本需重新标定；按 hi/lo 净数据反推的 2 字节速率倍数约 2.5 到 3。
- 失效条件：操作数来源链证明不了尾数上界时不许切 HF32；fp32 路径出现任何非零变化立即回退；极小 case 被 launch 地板吞掉收益；K 小或搬运受限时两条路线的收益都被封顶。

## 来源与关联

- 来源：hf32_operand_mode_exact_mantissa.md、hi_lo_split_compensated_narrow_mmad.md（`ops/ascendc/optimizations/ascendc_performance_strategy/cv_950/`），分别支持 HF32 路线的档位机制、四条红线与实测，以及 hi/lo 路线的分解机制、精度判据、回退顺序与只分解 B 的变体。
- 收尾段随路转换的精度边界见[Fixpipe 随路转换与量化](fixpipe-inline-quant-cast.md)。
- Matmul API 层的开销与旋钮见 [MatmulImpl 的固定开销与调优旋钮](matmulimpl-overhead-tuning-knobs.md)。
