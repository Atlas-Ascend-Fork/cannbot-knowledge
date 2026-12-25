---
title: 设备侧 bf16/fp16 标量：static_cast 不可用或产 0，标量运算禁用或与 VEC 舍入不同
summary: device 侧对 bf16/fp16 单值做 static_cast 时，SIMD 路径编译报 not support bf16 type cast，SIMT 路径实测静默输出 0；arch22 上 half 标量比较直接编译拒绝；fp16/bf16 标量算术走标量 FPU，与 VEC 流水同一算式可能舍出不同位。转换改 Cast 后 GetValue、SIMT 改显式 intrinsic、标量运算升 fp32 或走 VEC。
use_when:
  - bf16 标量读取代码在 bisheng 构建一轮即失败，错误行指向 bfloat16_t 的类型转换
  - SIMT kernel 改动后精度用例大面积偏差，最小用例打印发现转换结果恒为 0
  - ascend910b 构建失败，make_clean 重建后出现 half precision operation is not allowed in aicore function
  - kernel 里 half/bf16 标量算式的结果与向量版本或参考实现对不上位
platforms: [950, a2]
exec_model: [simd, simt]
scope: [kernel]
tags: [domain/precision, domain/compute-vector, symptom/compile-error, symptom/wrong-result, mechanism/compile-support, mechanism/rounding-mode, technique/vectorize-scalar, api/Cast, api/GetValue, api/Duplicate, api/ReinterpretCast]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/bf16_scalar_cast_unsupported.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/p_p27_bf16_scalar_conversion_cast_bf16_float_getvalue.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/simt_lowprecision_scalar_cast_intrinsic.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/arch22_half_scalar_op_banned.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/p_p56_all_scalar_arithmetic_in_bf16_fp16_must_go_throu.md
---

# 设备侧 bf16/fp16 标量：static_cast 不可用或产 0，标量运算禁用或与 VEC 舍入不同

## 适用条件

- kernel 里对 bf16/fp16 单值做读取、比较、算术或类型转换的代码：SIMD 路径的 `static_cast` 转换、SIMT 上下文的低精度转 float、`__aicore__` 函数内的 half 标量运算。
- 实测平台：Ascend 950（bisheng 后端，bf16 标量转换编译拒绝、SIMT static_cast 产 0、fp16/bf16 标量算术舍入差异）；ascend910b（arch22，CANN 9.1.0，half 标量比较编译拒绝，arch35 无此限制）。仅编译级验证与最小用例级验证的场景在正文标明。
- 不覆盖 host 侧类型选型（见关联卡片），不覆盖向量 Cast 的批量舍入语义本身。

## 要点

**先按执行路径判别。**

| 现象 | 路径 | 结论 |
| --- | --- | --- |
| 编译报 `not support bf16 type cast` | SIMD 标量代码 | bf16 标量 static_cast 在 bisheng 后端不支持 |
| 转换结果恒为 0、无编译错 | `__simt_vf__` 内 `static_cast<float>(half)` | 编译器未生成正确的数值转换，实测输出 0 |
| `half precision operation is not allowed in aicore function` | arch22 的 `__aicore__` 函数 | half 标量运算（含 `v != v`）被编译器禁止 |
| 标量算式与 VEC 版结果差若干位 | 任意 | 标量 FPU 与 Vector FPU 是不同硬件单元，舍入可不同 |

**SIMD 路径：转换留在 V pipe，转换完再取标量。** bf16 要标量值时先整块 `Cast(bf16→float)` 再 `GetValue`；直接 `Cast(bf16→half)` 是有损路径，bf16 指数 8 位宽于 half 的 5 位，值域会溢出成 inf。bf16 与 float 互转无损失，half 与 float 互转两条路都可用：

```cpp
// DataCopyPad 搬入后
PipeBarrier<PIPE_ALL>();
Cast(floatBuf, bf16Buf, RoundMode::CAST_NONE, count);  // bf16→float 无损
PipeBarrier<PIPE_V>();
float w = floatBuf.GetValue(i);  // float 标量读正常
```

只需读位模式时用 `ReinterpretCast<uint16_t>` 加移位，明确舍入、端序与别名语义，把位重解释当数值转换会产生完全错误的结果。

**SIMT 路径：显式 intrinsic。** `__simt_vf__` 里不可用 SIMD Cast，fp16/bf16 转 float 用 `__half2float` / `__bfloat162float`；也可按位操作还原（bf16 低位补 16 个 0 即为 fp32 位模式）。依赖 static_cast 或隐式转换的错误是静默的，精度用例因容限放宽可能漏检，最小用例要打印转换输出确认非 0。

**arch22 标量运算改位级。** half 的 NaN 判定等逐元素标量比较在 arch22 直接编译拒绝，按 IEEE 754 位格式用整数检查替代（指数全 1 且尾数非 0），`std::isnan` 在 kernel 环境也不可用：

```cpp
union { half h; uint16_t u; } cvt;
cvt.h = v;
bool isNan = ((cvt.u & 0x7C00U) == 0x7C00U) && ((cvt.u & 0x03FFU) != 0);
```

arch35 上 `v != v` 这类写法可以直接编译，跨 arch22/arch35 共用头文件时统一写位级，避免双轨维护。

**精度敏感的标量算术升 fp32 或走 VEC。** bf16/fp16 标量算术（如 `inv_std_h = 1.0f/std_h`、`pow` 展开）在标量 FPU 上执行，与 CANN 内部全走 VEC 流水（tensor op 加 Duplicate 广播）的结果可能不逐位一致，除法和 pow 最明显。要求与参考逐位对齐时，要么把标量提升到 fp32 再算，要么构造单元素张量走向量指令后 `GetValue(0)` 取回，代价是多一块小 scratch 和一次同步。

## 验证与边界

- SIMD bf16 转换限制来自 950 上 sort-select 类算子的负结果记录：bf16 标量 static_cast 编译被拒，改 VEC 转换后通过；reg_convert.h 的转换路径表（bf16→float 走 `asc_bfloat162float` 等）为该记录引用的 CANN 头文件内容，卡片未独立复验每个 intrinsic 名。
- SIMT static_cast 产 0 是 950 上 scatter 类算子排障的实测（最小用例复现，改 `__half2float` 后全例通过）；该行为在别的编译器版本是否复现未验证。
- arch22 half 标量运算禁用为 CANN 9.1.0 编译级实测，改位级后 arch22/arch35 构建均通过；NaN 传播功能的上板用例验证在当时阶段尚未执行，位级检测逻辑的正确性待板上确认。bf16 的 NaN 位掩码（指数 8 位）未验证。
- 标量与 VEC 舍入差异属推断加单点观测（op 联调中发现标量路径算式与 CANN 向量路径不逐位一致），未做成对的位级对比实验；"除法与 pow 必须走 VEC"是建议性结论。
- 换 CANN 版本后先以最小 kernel 做编译探测再批量使用；已通过最小编译验证的标量操作不受上述限制。

## 来源与关联

- 来源：bf16_scalar_cast_unsupported.md、p_p27_bf16_scalar_conversion_cast_bf16_float_getvalue.md、simt_lowprecision_scalar_cast_intrinsic.md（`ops/ascendc/optimizations/`），支持 SIMD/SIMT 两类转换限制与正确写法；arch22_half_scalar_op_banned.md（`ops/ascendc/runbooks/compilation/`），支持 arch22 标量运算禁用与位级 NaN 检测；p_p56_all_scalar_arithmetic_in_bf16_fp16_must_go_throu.md（`ops/ascendc/optimizations/`），支持标量与 VEC 舍入差异及升精度建议。
- x86 主机上写 golden 的 fp16/bf16 类型选型见 [x86 主机 __fp16 不可用，按架构选 _Float16](host-fp16-type-selection.md)。
- bf16 标量 GM 读写丢 NaN 位模式见 [fp16 转换丢 NaN 与 bf16 标量 GM 位模式丢失](../../precision/special-values/fp16-nan-payload-conversion.md)。
- 半精度算子的升精度计算链与不支持 bf16 的向量 API 清单见 [低精度计算链升 fp32](../../precision/conversion-and-rounding/low-prec-chain-fp32.md)。
