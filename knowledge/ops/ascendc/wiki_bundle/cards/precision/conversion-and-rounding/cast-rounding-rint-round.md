---
title: Cast 舍入模式按方向选：缩精度 CAST_RINT，扩精度 CAST_NONE，fp32 转 int32 会饱和
summary: fp32 缩到 bf16/fp16 用 CAST_RINT（IEEE RNE），CAST_ROUND 是半值向上，与 PyTorch 不一致；half/bf16 扩到 fp32 用 CAST_NONE，误用 CAST_RINT 产垃圾值；fp32 转 bf16 用 CAST_NONE 输出全 0；fp32 转 int32 NPU 饱和到 INT32_MAX 而 numpy 给 INT32_MIN，掩码改写对齐。
use_when:
  - 精度比对只有 bf16 用例失败，diff 是 0.3 到 0.7 的符号或量级错误
  - fp32 转 int32 的输出与 numpy golden 逐位 0% 匹配，kernel 出 INT32_MAX、golden 是 INT32_MIN
  - 改了舍入模式 MARE 不动，怀疑还有别的精度问题
  - kernel 里同一 Cast 全文件统一用一种 RoundMode
platforms: [950]
exec_model: [simd, regbase]
scope: [kernel]
tags: [domain/precision, domain/compute-vector, symptom/precision-mismatch, symptom/wrong-result, mechanism/rounding-mode, mechanism/saturation, technique/dtype-stratify, api/Cast, api/RoundMode, api/CAST_RINT, api/CAST_ROUND, api/CAST_TRUNC]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/cast_rint_not_cast_round_ieee_rne.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/bf16_cast_cast_rint.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/p_p52_cann_op_precision_contract_bf16_fp16_reduction_m.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/fp32_int32_cast_overflow_saturate_vs_indefinite.md
---

# Cast 舍入模式按方向选：缩精度 CAST_RINT，扩精度 CAST_NONE，fp32 转 int32 会饱和

## 适用条件

- kernel 内做 fp32 与 bf16、fp16、int32 之间的 `Cast`，需要与 torch、numpy 参考对齐或排查精度失败。RoundMode 的方向语义在 Ascend 950（950PR 与 950DT）加 CANN 9.1.0 实测；a2、a3 未验证。
- 归约链路（bf16/fp16 输入先升 fp32 归约再回写）取自 CANN 内置归约算子的固定 DAG，适用 LayerNorm、Softmax、Sum、Mean 一类归约及其 backward。
- int32 对齐配方依赖算子语义保证结果非负（sqrt(sum(x^2))）；可能输出负值或 NaN 的 fp32 转 int32 场景要补负向与 NaN 分支。其他 dtype 组合（bf16 与 int32 互转、fp32 转 fp8 等）的 RoundMode 未验证，逐组合查头文件的 SupportedRoundMode 校验。

## 要点

**RoundMode 按 Cast 方向选，不按 dtype 全局选。**

| 方向 | 模式 | 依据 |
| --- | --- | --- |
| half、bfloat16 到 fp32（扩精度） | CAST_NONE | 无舍入需求；官方 top_k_top_p_sample.h 对 half/bfloat16 到 float32 同用 CAST_NONE |
| fp32 到 bf16（缩精度） | CAST_RINT | IEEE RNE，torch 默认 |
| fp32 到 fp16（缩精度） | CAST_RINT；移植时镜像上游逐 dtype 的选择 | 上游对 fp16 出口有用 CAST_NONE 的先例 |
| fp32 到 int32 | CAST_TRUNC 加溢出改写，见下 | 硬件饱和语义与 numpy 相反 |

**缩精度对齐 RNE 用 CAST_RINT，不用 CAST_ROUND。** CAST_ROUND 是半值向上（0.5 恒进位），CAST_RINT 是 IEEE 754 RNE（半值按保留末位奇偶）。torch 与绝大多数 IEEE 硬件默认 RNE：实测一个算子 fp32 到 bf16 用 CAST_ROUND 时 42/50 PASS（bf16 用例全挂），换成 CAST_RINT 后 49/50。

**扩精度误用 CAST_RINT 产垃圾值。** 同一份 fp16/bf16 实现里 fp16 扩精度用 CAST_NONE、bf16 误用 CAST_RINT 时，fp16 全过、bf16 全挂且错误是大幅的：got=0.437500 exp=-0.012787 一类符号翻转、量级错误，diff 0.3 到 0.7，超 bf16 容差三个数量级，放宽容差盖不住。判别要两点同时成立：同实现按 dtype 分层后只有 bf16 错、且错误模式是 garbage 而非小 diff；扩精度的 widenMode 按 dtype 条件取值把 CAST_RINT 给了 bf16。根因是 Cast 指令在该方向对该模式的行为非法或未定义。

**fp32 转 bf16 用 CAST_NONE 输出全 0 或垃圾。** 头文件证据：cast_none 支持表不含 Tuple<bfloat16_t, float>（降精度）；部分条件组合下 CAST_NONE 被静默改写为 CAST_RINT，另一些组合编译期拒绝（"roundMode can't be CAST_NONE when float to bfloat16_t!"）。走到既不报错也不正确转换的组合时，BF16 用例输出全 0（MERE=1.00e+00）或 MARE 高达 9.30e+06，FP16 与 FP32 用例正常。修法是按方向逐处判定：升精度保持 CAST_NONE，降精度改 CAST_RINT；全文件 replaceAll 把升精度一起改掉，实测导致原本通过的 FP16 用例回归。

**归约的固定链路。** bf16/fp16 输入的归约遵循五段结构：CopyIn、Cast 到 fp32（CAST_NONE，无损）、归约在 fp32、Cast 回原 dtype（CAST_RINT）、CopyOut。舍入模式改了 MARE 仍不动时，问题多半在 cast 链：某段该落到原生 dtype 的中间量留在了 fp32，去读参考实现的中间 .to(native) 调用，单换舍入模式救不回来。

**fp32 到 int32 的溢出语义与 numpy 相反。** NPU 向量 Cast（CAST_TRUNC 加 NO_SAT 实测）对越界值饱和到 INT32_MAX=2147483647；numpy 走 x86 cvttss2si 的 integer indefinite 语义，对一切越界、±Inf、NaN 返回 INT32_MIN=-2147483648，并打印 RuntimeWarning: invalid value encountered in cast。fp32 里 2147483647 已舍入为 2^31，fp32 可表示的最大小于 2^31 的值是 2147483520.0，所以 v >= 2147483648.0f 即判溢出。结果非负的算子只需判正向溢出：

```cpp
AscendC::Reg::Duplicate(threshReg, 2147483648.0f);
AscendC::Reg::Compare<float, CMPMODE::GE>(ovrMask, f32Reg, threshReg, mask);
AscendC::Reg::Cast<int32_t, float, kCastTraitFromFp32Int32>(iReg, f32Reg, mask);
AscendC::Reg::Duplicate(minReg, static_cast<int32_t>(-2147483647 - 1));
AscendC::Reg::Select(iReg, minReg, iReg, ovrMask);   // 越界元素改写为 INT32_MIN
```

NO_SAT 不改变 fp32 到 int32 正向越界的饱和结果（实测）；硬件没有可表达的"越界到 INT32_MIN"模式，掩码改写是 Reg 向量层唯一路径。

## 验证与边界

- 实测（950PR 加 CANN 9.1.0）：CAST_ROUND 换 CAST_RINT 后一个算子从 42/50 升到 49/50；bf16 扩精度垃圾值与 fp32 转 bf16 全 0 两个事故各自修复闭环；int32 对齐后全量 int32 子集 157 例 0 FAIL。
- 中点位型对照（950DT，CANN 9.1.0，Memory Cast 重载，fp32 缩 bf16）：CAST_TRUNC 在混合符号与负数中点两组各偏离参考 6/16，CAST_RINT 为 0/16；负数中点 0xbf818000 截断得 0xbf81、RINT 得 0xbf82。精确可表示值与中点下侧各版均为 0/16。
- fp32 到 fp16 的缩精度存在两种实测并存：上游对 fp16 出口用 CAST_NONE 且位级对齐（fatrelu 类算子）；另一处降精度统一 CAST_RINT 也全过。移植时镜像上游的逐 dtype 选择，不要统一默认。
- 可能产出负值或 NaN 的 fp32 转 int32 场景要补 Compare LT -2^31 与 NaN 分支；golden 换平台（ARM 饱和返回 INT32_MAX）时对齐目标不同，先探针确认。
- NO_SAT 下仍饱和的硬件语义只有实测现象，没有文档证据；fp16/bf16 输出路径的溢出未加同类保护（未在本环境触发失败）。

## 来源与关联

- 来源：cast_rint_not_cast_round_ieee_rne.md、bf16_cast_cast_rint.md（ops/ascendc/runbooks/precision/），支持 RNE 语义、方向判别表与两个事故闭环；p_p52_cann_op_precision_contract_bf16_fp16_reduction_m.md（ops/ascendc/optimizations/），支持归约五段链路；fp32_int32_cast_overflow_saturate_vs_indefinite.md（ops/ascendc/runbooks/precision/），支持 int32 饱和语义与掩码改写配方。
- bf16/fp16 计算链的升精度与回退全貌见 [半精度算子的升精度、计算、回退链；哪些向量 API 不支持 bf16](low-prec-chain-fp32.md)。
- 手写位级转换的 RNE 偏置与次正规阈值见 [手写 fp32 与 fp16/bf16 位级转换：RNE 偏置、次正规阈值、bf16 取高 16 位](handwritten-float-cast-rne.md)。
