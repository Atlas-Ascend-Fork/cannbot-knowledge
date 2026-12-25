---
title: fp16 bf16 逐元素链迁回原生 half 域：发射槽减半；Reg 类型表不含 bfloat16_t
summary: 半精度 dtype 在 fp32 加宽域里逐元素计算时，每个 256B 向量槽只填 64 lane，fp16 bf16 用例字节数减半却与 fp32 一样慢。把逐元素链按同一算子序迁回原生 half 域（128 lane）；bf16 经 bf16 与 half 交叉 cast 借用 half 通路，dav_3510 的 Reg 类型表不含 bfloat16_t；精度按容差门验收。
use_when:
  - fp16 或 bf16 用例的 vec 耗时与 fp32 几乎相同，字节数只有一半却没变快
  - 链写成 upcast 到 fp32 算完再 downcast，oneRepSize 被 fp32 宽度锁死在 64
  - bf16 想直接调 Reg 的 Div、Exp、Abs，类型表里没有 bfloat16_t
  - 迁移后精度只能用容差门验收，需要预验 half 域的舍入余量
platforms: [950]
exec_model: [regbase]
scope: [kernel]
tags: [domain/compute-regbase, domain/precision, symptom/perf-regression, mechanism/instruction-throughput, mechanism/cast-chain, api/RegTensor, api/LoadAlign, api/DIST_NORM, api/UnPack]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/native_narrow_half_domain_compute.md
---

# fp16 bf16 逐元素链迁回原生 half 域：发射槽减半；Reg 类型表不含 bfloat16_t

## 适用条件

- RegBase/MicroAPI 写法的 fp16、bfloat16_t 逐元素或融合链，当前以 fp32 加宽域实现（upcast、64 lane fp32 链、downcast 往返），aiv_vec 是唯一或主导关键路径。
- 在 Ascend 950（dav_3510）上经四个逐元素算子与一个归一化算子实测，来源未注明 CANN 版本。前提是链上每个算子在该后端 Reg 类型表内支持 half（binary、binary_scalar、cmpsel、Exp 与 Ln、Div 等）。
- 不覆盖：要求位级等价的验收场景，本机制是浮点半精度的近似迁移；half 域会溢出的子链；元素数不能被 128 整除的 masked 尾 rep，保持 64 lane 路径；fp32 用例一律走原路径。

## 要点

**先认指纹。** 半精度 dtype 在 fp32 加宽域里逐元素执行时，每个 256B 向量槽只填 64 个 fp32 lane，per-element 发射条数与存储 dtype 无关：fp16、bf16 用例字节数是 fp32 的一半，vec 耗时却与 fp32 几乎相同（实测一个 relu 加 softmax 算子，fp16 与 bf16 的 vec 36.6us 对 fp32 的 35.2us），甚至更慢。msprof 里 aiv_vec 是唯一或主导关键路径时，这就是发射槽浪费一半的指纹。

**迁回原生 half 域。** 把链按与 fp32 完全相同的多项式形式与算子顺序迁回 half 域，oneRepSize 从 64 改为 128，每条向量指令覆盖 128 lane，发射槽约减半。实现上把硬编码 float 的模板拆成存储类型与数学类型两个参数（RegTensor<T>、UpdateMask<T>、oneRepSize = GetVecLen()/sizeof(T)）。fp16 用 DIST_NORM 直载直存，0 cast。实测：GeluSoftplus geomean 1.44 倍（fp16 vec 降 50.2%、bf16 vec 降 44.5%），GeluAll fp16 1.81 倍、bf16 1.63 倍，ForeachDiv 1.06 倍，ReluSoftmax 每 128 元素的向量指令从 30 条降到 23 条。

**bf16 借用 half 通路。** dav_3510 的 Reg 类型表里 Div、Exp、Abs 只接受 half 与 float，不含 bfloat16_t；Reg::Cast 只有 f32 收缩到 f16 与 bf16 的方向和 packed 的 bf16 与 f16 互转，没有宽化方向，bf16 的原生域计算被这个 API 面堵死。出路是经 bf16 与 half 的精确交叉 cast 借用 half 数据通路：packed b16 LoadAlign，单条 Reg::Cast<half, bfloat16_t>（CastTraits 取 NO_SAT、CAST_RINT、ZEROING），跑同一 half 链，再单条 Reg::Cast<bfloat16_t, half, CAST_RINT>，packed b16 StoreAlign，全程不做 32 位槽解包。bf16 到 half 只对范围内值精确，因为 8 位尾数扩进 10 位。后端没有 packed vcvt 时，同机制内降档为 fp32 桥接的两跳 cast。

**dtype 门控与回退臂。** fp32 与 legacy bf16 路径用编译期 constexpr 或 if constexpr 派发，逐字节不变；f32Buf 一类 staging 只给 bf16 分配，fp16 不再分配。half 域不能表达或会溢出的子链保留 fp32 尾：实测例子里 tanh 模式的 exp(2z) 在 |z| 大于 5.5 时溢出 fp16，该子链保持 fp32。元素数对 128 取余非零的 masked 尾 rep 保持 64 lane 路径。half 域字面量必须是 fp16-RNE 精确可表示的常量。

**精度按容差门验收。** 16 bit 的 relu、max 与 half 到 f32 的 upcast 是精确的，新增误差只来自 half 域的 Div、Exp 等超越函数。先跑 CPU 逐 op 舍入仿真预验 MERE 与 MARE 余量，再上设备：实测 GeluAll fp16 的设备 MERE 7.820e-04 到 7.825e-04，与 CPU 仿真 7.8207e-04 吻合（0.801 倍于 2^-10 门槛），证明设备 f16 的 vdiv、vexp 是 round-to-nearest；GeluSoftplus 设备与仿真偏差小于 2%。fp16 native vdiv 的 1 到 2 ulp（相对误差不超过 2^-11）落在 2^-10 门槛内。对抗面要覆盖溢出、零与小分母、NaN 一类边界值。

**一条已证伪的实现形态。** 在 packed register 上直接做 Cast（RegLayout ZERO/ONE 的 Part-Cast 变体）实测 12 个 half dtype case 的 MERE 约 0.34 全部失败，fp32 对照全过；改用 UnPack（LOWEST/HIGHEST）后 20/20 通过。编译面失败先查 cast trait 与 half 编码，同机制内降档（hybrid fp32 尾、两跳 cast、单 dtype 门控）再放弃。

## 验证与边界

- 实测（Ascend 950，dav_3510，CANN 版本来源未注明）：五个算子精度全部 20/20，收益 1.06 到 1.44 倍，fp16 分支最高 1.81 倍；未触碰的 dtype 路径位级一致，或落在 0.2% 噪声带内。
- bf16 交叉 cast 链实测 MERE 9.78e-04 到 9.80e-04，为 2^-7 门槛的 0.125 倍。
- 推断：发射槽约减半来自 lane 数翻倍，实际倍数取决于链上超越函数的占比。GeluSoftplus 的精度对抗面全是 4096x4096、值域 [-1,1]、无 inf 与 NaN，覆盖不均，泛化前先补边界值域。
- 失效条件：half 域溢出的子链迁入即错（exp(2z) 在 |z| 大于 5.5）；要求位级等价的场景不适用；目标 dtype 增益不足 5% 或 half 指令非全宽单发射时不划算；fp32 或非目标 dtype 路径出现超出噪声带的回退，说明 dtype 门控失效。

## 来源与关联

- 来源：native_narrow_half_domain_compute.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持判别指纹、bf16 借道配方、容差门口径与全部实测数字。
- 升宽到 fp32 域的精度链与回退见[低精度计算链升精度 fp32](../../precision/conversion-and-rounding/low-prec-chain-fp32.md)。
- RegTensor 驻留寄存器的计算链组织见[中间结果留在 RegTensor 的计算链](../../implementation/compute/regtensor-resident-compute-chains.md)。
- 指令吞吐分级见[向量指令吞吐相差约 16 倍](vec-instruction-throughput-tiers.md)。
