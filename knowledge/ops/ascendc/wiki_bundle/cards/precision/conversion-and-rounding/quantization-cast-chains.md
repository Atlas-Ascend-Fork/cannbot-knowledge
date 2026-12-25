---
title: 量化输出 cast 链：边界钳制、FP8 舍入模式与 int8 容差内压缩
summary: 量化算子的精度处理有三件事：Maxs 与 Mins 把结果钳到 [quant_min, quant_max]，按训练或推理场景选 RINT、FLOOR、TRUNC 舍入，FP8 输出强制 RINT。输出 int8 且官方容差 abs diff ≤1 时，f32→i32→f32→half→int8 可以压成 f32→half(RINT)→int8(SAT,RINT)，条件是保留饱和并覆盖 NaN/Inf/±128。
use_when:
  - 动态量化尾部排着 f32→i32→f32→half→int8 加两次 clamp，VEC 指令数成为瓶颈
  - 量化输出要同时支持 INT8、FLOAT8_E4M3FN、FLOAT8_E5M2、HIFLOAT8 多种 dtype
  - 反量化结果偶发越过 [quant_min, quant_max]，对比在边界值上失败
platforms: [950, a2]
exec_model: [simd]
scope: [kernel]
tags: [domain/precision, domain/compute-vector, symptom/precision-mismatch, mechanism/saturation, mechanism/rounding-mode, mechanism/cast-chain, api/Cast, api/Maxs, api/Mins, api/CAST_RINT, api/CAST_NONE]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/a8_quant_precision.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/d4_fp8_int4_conversion.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/cast_chain_fusion_int8_tolerance.md
---

# 量化输出 cast 链：边界钳制、FP8 舍入模式与 int8 容差内压缩

## 适用条件

- 量化类算子（动态量化、反量化加 bias）的输出 cast 链与边界处理。Maxs/Mins 钳制与 bias 路径来自 a2 上的参考实现素材，素材本身未注明上板验证，按机制参考消费；int8 cast 链压缩在 950（A5）动态量化算子族上实测通过。
- int8 压缩的适用前提：官方 int8 容差允许 abs diff ≤1、饱和语义可保持、用例覆盖 NaN/Inf/边界。要求位级一致 golden 的场景不适用。
- 来源覆盖的输出类型是 INT8 与 FP8（FLOAT8_E4M3FN、FLOAT8_E5M2、HIFLOAT8）；标题里的 INT4 没有给出具体类型清单，照此卡使用前先核对目标平台的 dtype 支持。

## 要点

**量化边界用 Maxs 与 Mins 钳制。** 浮点计算误差会让量化结果越过量化范围，参考实现在 int32 中间量上先 Maxs 后 Mins 双向钳到 [quant_min, quant_max]，保证即使有误差也不越界：

```cpp
Maxs(curInt32Temp, curInt32Temp, static_cast<int32_t>(quantMin), calCount);
Mins(curInt32Temp, curInt32Temp, static_cast<int32_t>(quantMax), calCount);
```

**bias 的类型决定加法在转换的哪一侧。** INT32 bias 先做整型加再转 fp32，整型加没有舍入误差；float bias 先转 fp32、乘完 scale 再加。参考实现因此维护两条反量化路径，代价是多一套计算分支与更多类型转换指令。

**FP8 输出强制最近偶数舍入，其他场景按需选。** 参考实现支持五种舍入模式：RINT（默认，四舍五入到最近偶数，Banker's rounding）、ROUND、FLOOR（向下取整）、TRUNC（向零取整）、CEIL（向上取整）。训练量化通常用 RINT 减少累积误差，推理量化可能需要 FLOOR 或 TRUNC 满足特定硬件要求，FP8 输出强制 RINT 以符合标准。输出 dtype 组合上，参考实现的输入是 fp16/bf16，输出是 INT8 与三种 FP8 类型，kernel 按 dtype 分支选择 Cast 舍入（来源原文：half 分支写 CAST_NONE，BF16 分支写 CAST_RINT）。

**int8 尾部 cast 链在容差内压缩。** 判别信号：量化尾部排着 f32→i32→f32→half→int8 加两次 clamp，VEC 指令数是热点。三条前提全部满足才动手：官方 int8 容差允许 ±1；饱和语义能保持；测试覆盖 NaN、Inf、±128、全 0。做法是把中间整数往返整段省掉：

```cpp
// f32→i32→f32→half→int8+2clamp 压成两步
Cast(halfTmp, xF32, RoundMode::CAST_RINT, count);   // half RINT 在 [-128,127] 内误差 ≤1
Cast(yInt8, halfTmp, RoundMode::CAST_RINT, count);  // 收尾带 SatMode 饱和
```

压缩的精度依据是半精度 RINT 在 [-128,127] 范围内误差不超过 1，正好落在 int8 容差内；饱和必须保留。不适用的情况有三种：golden 要求位级一致；输出可能超 int8 又不允许饱和；中间 i32 还有舍入之外的用途（比如参与其他计算）。回滚信号：max|diff| 超过 1 或 NaN/Inf 用例失败，回退原 cast 链。

## 验证与边界

- int8 压缩在 950（A5）动态量化算子族实测：精度 20/20，NaN/Inf/边界正确，max|diff| ≤1；性能相对基线有可测提升，具体倍数来源未给出，关键 shape 无回归。
- Maxs/Mins 钳制与 bias 双路径、FP8 舍入模式是参考实现的工程做法描述（素材标 a2），没有附带精度实测数据；复用前按目标平台 Cast 契约与上板结果核对。
- 两个素材对舍入标注有一处矛盾：一个素材把 CAST_RINT 注为四舍五入、CAST_ROUND 注为向最近偶数舍入，另一个素材明确 RINT 是最近偶数（Banker's rounding）。本卡取最近偶数口径，落地前以目标平台头文件为准。
- 容差收紧到 0（逐位一致）或数值范围超出 [-128,127] 且不允许饱和时，int8 压缩不成立。
- 每行独立计算统计量、维护多条 dtype 路径会增加编译时间与代码复杂度，需要更多测试覆盖。

## 来源与关联

- 来源：a8_quant_precision.md（`contrib/ascendc/optimizations/evolution_strategies/cards/`），支持 Maxs/Mins 边界钳制与 INT32 bias 先加后转的路径划分；d4_fp8_int4_conversion.md（同目录），支持五种舍入模式、FP8 强制 RINT 与输出 dtype 组合；cast_chain_fusion_int8_tolerance.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持 int8 容差内压缩、适用与排除条件及 20/20 实测结论。
- SatMode 饱和会把 NaN、Inf 一并饱和掉，见 [Cast 饱和模式丢 NaN 与 Inf](../special-values/cast-satmode-drops-nan-inf.md)。
- CAST_RINT 与 CAST_ROUND 的半值舍入差异见 [CAST_RINT 与 CAST_ROUND 的取舍](cast-rounding-rint-round.md)。
- 半精度输入升 fp32 计算的标准链见 [半精度算子升 fp32 计算再回退](low-prec-chain-fp32.md)。
