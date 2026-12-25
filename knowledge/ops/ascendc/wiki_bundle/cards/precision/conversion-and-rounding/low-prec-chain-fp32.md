---
title: 半精度算子升 fp32 计算再回退：bf16 向量 API 缺位与回退舍入
summary: fp16/bf16 输入的浮点算子用 Cast 升到 fp32 计算再 Cast 回原类型，兼顾精度与动态范围。bfloat16_t 不被 ReduceSum、Exp、Tanh 等大量向量 API 支持，Cast 是唯一明确声明支持的双向通路。回退舍入用 CAST_RINT 对齐 RNE 参考，CAST_ROUND 会在舍入边界值上产生稀疏相对误差尖峰。
use_when:
  - fp16 用例与参考差 1 ULP（max_abs_diff 0.0078125），fp32 用例逐位通过，参考是 torch_npu 融合算子
  - bfloat16_t 作模板类型调 ReduceSum、Exp、Tanh 等向量 API 编译失败，提示类型不在支持列表
  - fp32 结果用 CAST_ROUND 窄化回 fp16，MERE 约 6.78e-7 而 MARE 单点约 0.103 超过 0.1 门槛
platforms: [950, a3]
exec_model: [simd]
scope: [kernel]
tags: [domain/precision, domain/compute-vector, symptom/precision-mismatch, symptom/compile-error, mechanism/cast-chain, mechanism/rounding-mode, mechanism/platform-capability, api/Cast, api/CAST_NONE, api/CAST_RINT, api/ReduceSum, api/Rsqrt]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/ol_120_fp32_internal_single_cast_rint.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/fp16_cast_up_fp32_compute_cast_down_chain.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/fp32_to_fp16_cast_matches_rne_oracle.md
---

# 半精度算子升 fp32 计算再回退：bf16 向量 API 缺位与回退舍入

## 适用条件

- 半精度输入（fp16/bf16）、内部做浮点运算、输出回原类型的算子。fp32 输入输出、纯整数或位运算路径不需要升精度。
- 升精度链在 Ascend950PR 上经 CANN 9.0.0（ApplyAdamV2）与 CANN 9.1.0（GroupNorm、Mish、grid_sampler_3d）验证。回退舍入的实测来自 a3 上的 ApplyRotaryPosEmb（来源未注明 CANN 版本）。bf16 的 API 支持表按 CANN 9.1.0/arch35 官方 API 文档逐个核对。
- 不覆盖 int8 等整型 dtype 的转换舍入、输出 dtype 与输入不同的混合精度，以及 RegBase 寄存器内完成全链的路线（见验证与边界）。

## 要点

**先判别要不要升精度，按参考来源定形态。** 参考实现是 CANN 融合的 `torch_npu.<op>` 时，fp16/bf16 用例报 1 ULP 差（fp16 的 max_abs_diff 0.0078125、bf16 的 0.00390625），fp32 用例逐位通过：CANN 融合算子内部把输入提升到 fp32、整条计算链用 fp32、最后按 IEEE RNE 一次回退。kernel 要复刻同一形态，native-T 逐 op 计算在抵消项上与它差 1 ULP，大量 fp16/bf16 用例过不了；每个 fp32 op 之间都 cast 回 T 再 cast 上来（roundtrip）同样错，会累积舍入误差。参考是 CPU 侧 `torch.nn.functional` 时结论相反，native-T 逐 op 计算才匹配 CPU 语义。

**bf16 直算编译不过时，查 API 缺位清单。** CANN 9.1.0/arch35 文档的模板参数表逐个确认：Exp、Tanh、Log、Abs 只支持 half 与 float；Mul、Adds、Muls、Maxs 支持 half、int16_t、int32_t、float，均不含 bfloat16_t。归约侧 ReduceSum、Sub、Rsqrt 同样不支持 bfloat16_t。Cast 是唯一被明确声明支持 bfloat16_t 与 float 双向转换的通路。fp16 的支持面更宽，但归约和方差对精度敏感，Rsqrt 的 half 精度不足。这三类问题都用同一条链解决。

**标准链：升精度、计算、回退。**

```cpp
// 搬入 T（2 字节原生 dtype），升 fp32：CAST_NONE 无损位扩展
Cast<float, T>(xF32, xInput, RoundMode::CAST_NONE, count);
// fp32 计算链，op 顺序须与参考公式一致
// 回退：CAST_RINT 就近舍入（round-to-nearest-even）
Cast<T, float>(yOutput, yF32, RoundMode::CAST_RINT, count);
```

CAST_NONE 升精度无精度损失；CAST_RINT 比 CAST_TRUNC 的截断偏置小，截断会把大数系统性偏小。

**实现上有四个实测约束。** Cast 显式写双模板参数 `Cast<dst, src>`。Cast 结果放 TBuf（VECCALC 位置），不复用队列 tensor：队列 tensor 是 T（2 字节），Cast 目标是 fp32（4 字节），尺寸与类型都不匹配。UB 预算按 dtype 路径单独记账，BF16 路径队列保持 bf16（按 2 字节搬运最小带宽）、计算区全 float，实测每元素 24 字节对 fp16 直算路径的 14 字节，ubFormer 要相应压低。同步上，升精度 Cast 是 V pipe 写，之后的 GetValue 标量读要经 `TQue` EnQue/DeQue 完成跨 pipe 同步，直接读会拿到旧值；降精度 Cast 与同一 V pipe 上的 Duplicate 按序执行，TBuf 中转即可。

**RoundMode 写全限定形式。** CANN 9.0.0/Ascend950 上裸写 `CAST_NONE` 编译失败，须写 `RoundMode::CAST_NONE`。部署后编译报 Cast 相关错误而源码带前缀时，先查算子包 vendor 目录里缓存的旧头文件，重新编译部署算子包后消失。

**回退舍入模式按参考的舍入契约选。** CAST_RINT（nearest-even）与 PyTorch 默认舍入逐位一致；CAST_ROUND 是 away-from-zero，两者只在精确 0.5 中点值上落到相邻可表示数。实测反例（a3，ApplyRotaryPosEmb）：fp32 结果用 CAST_ROUND 窄化，20 个 fp16 用例挂 4 个，失败样例 MERE 约 6.78e-7 而 MARE 约 0.103 超 0.1 门槛，相对误差按 `|y-ref|/(|ref|+1e-7)` 把小参考值附近的一个量化步长放大成稀疏尖峰；改成 CAST_RINT 后定向失败集合全部通过、完整回归 30 passed。默认用 CAST_RINT；设计契约明确要求 away-from-zero 且容差能容纳中点差异时才用 CAST_ROUND，golden 做逐位比对且输入含中点值时必须 CAST_RINT。

## 验证与边界

- ApplyAdamV2 FP16 链：直调探针全通过，ST NPU 含 FP16 全量用例 2895/2895（CANN 9.0.0，rtol=1e-3、atol=1e-4）。
- grid_sampler_3d fp16：标量隐式转换替换为 count 模式 Cast 后，ST Real 上板 99/99（59 fp32 + 40 fp16），fp16 全局最大 MARE 8.850e-04（阈值 9.766e-04）（CANN 9.1.0）。
- GroupNorm 三 dtype：编译、UT 26/26、Mock ST 全量 716/716 通过，fp16 用例 MERE 约 1.76e-04（阈值 9.77e-04）；Real 模式 fp16/bf16 上板精度当时未完成。Mish BF16 路径只有编译与 host UT 验证，上板精度与性能未测，采用前先补实测。
- a3 的 CAST_RINT 修复限最终窄化舍入契约；oracle 不是 round-to-nearest-even 时 CAST_RINT 反而错。这条链不解决 fp32 计算顺序、FMA 与非 FMA、溢出和 NaN/Inf 传播差异，修复后原信号未闭合就回到根因诊断。
- 两次整块 Cast 带来额外指令与 UB 流量，与原生半精度计算没有成对性能数据，不构成性能结论。dtype 支持表绑定 CANN 9.1.0/arch35 文档，其他版本或架构若已支持 bf16 直算，这条通路退化为多余开销。
- RegBase 路线被实测否掉：Tanh 不在 VF-safe 一元寄存器计算白名单（Abs/Relu/Exp/Sqrt/Ln/Log/Log2/Log10/Neg/Not），寄存器内无法完成完整链路；对 memory-bound 的 elementwise 算子收益不抵复杂度。
- fp32 到 fp16 的 CAST_RINT 次正规区间行为未做位级专项验证，靠同型舍入的 golden 对照在阈值内通过。

## 来源与关联

- 来源：ol_120_fp32_internal_single_cast_rint.md（`ops/ascendc/runbooks/precision/`），支持按参考来源选形态的判别表与 1 ULP 失配信号；fp16_cast_up_fp32_compute_cast_down_chain.md（同目录），支持升精度链、bf16 API 缺位清单、TBuf 与跨 pipe 同步写法及 RoundMode 前缀要求；fp32_to_fp16_cast_matches_rne_oracle.md（同目录），支持 CAST_ROUND 回退的稀疏 MARE 尖峰与 CAST_RINT 修复实测。
- 舍入模式的半值差异与 fp32 转 int32 的口径见 [CAST_RINT 与 CAST_ROUND 的取舍](cast-rounding-rint-round.md)。
- Rsqrt、Reciprocal 在半精度下的精度地板见 [Reciprocal 查表近似与 Tanh 精度地板](../special-values/intrinsic-ulp-reciprocal-tanh.md)。
- 想留在原生 half 域直算的收益与限制见 [逐元素链迁回原生 half 域](../../optimization/compute-efficiency/native-half-domain-128-lane.md)。
