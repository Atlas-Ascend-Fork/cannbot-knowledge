---
title: 3510 上 Exp 把 subnormal 清零、大输入溢出 inf：判别与 clamp 上界
summary: 3510（950）默认不支持 subnormal，Exp、Ln、Reciprocal、Sqrt、Rsqrt、Div 在计算中把 subnormal 按 0 处理，sigmoid 类分支在极值输入下表现为 actual=0 或 inf 级大数。判别看失败位置的 Actual 是否为 0、z 是否落在 exp 的 subnormal 或溢出区间；溢出类用固定 50 上界 clamp，上界不能取用户 threshold，subnormal 区间失配在 FTZ 平台没有等价改写可救。
use_when:
  - 失败位置 Golden 是有限值而 Actual=0.000000，z 约 -88，gradOutput 达 ±FLT_MAX
  - fp16/bf16 用例 threshold 较大（如 17.67）或 grad=inf，mare 超阈达数十倍
  - 极端值域用例输出 3.403e+38 而 Golden=0，固定小值域用例不触发
  - 从 2201 迁到 3510 后极值用例新增精度失败，怀疑与 subnormal 处理有关，或者想给 Sqrt、Div 换高精度档
platforms: [950]
exec_model: [simd, regbase]
scope: [kernel]
tags: [domain/precision, domain/compute-vector, symptom/precision-mismatch, mechanism/ftz, mechanism/overflow, mechanism/nan-propagation, technique/guard-check, api/Exp, api/Reciprocal, api/Div, api/SqrtConfig, api/DivConfig]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/exp_intrinsic_ftz_subnormal.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/softplusv2grad_vf_form_b_exp.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/arch35_sigmoid_z_exp_inf_sig_0.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/cross_gen_migration_guide/3510_arch_migration/2201_to_3510_guide/basic_api_migration.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/exp_clamp_upper_bound_must_decouple_from_user_threshold.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/ol_147_a5_subnormal_handling_via_lnconfig_algo_for_ln_sqr.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/st_continuous_run_fail_independent_repro_pass.md
---

# 3510 上 Exp 把 subnormal 清零、大输入溢出 inf：判别与 clamp 上界

## 适用条件

- 3510（Ascend 950）上含 Exp、sigmoid、softplus 类分支且输入可落极值区间的 kernel，以及从 2201 迁移到 3510 后新出现的极值精度失败。
- 三类判别签名与修复实测来自 Ascend950PR（arch35）上的 softplus_v2_grad 排查，CANN 9.0.0-beta.2。3510 默认 subnormal 按 0 的机制与 config、编译选项用法来自官方迁移文档。
- a2/a3 的 Exp 溢出阈值与 FTZ 行为未实测，结论仅对 3510 成立。gradOutput 恒为常规量级时 subnormal 乘 grad 本身下溢为 0，FTZ 与否无差，本卡判别只在极端 gradOutput 下必要。

## 要点

**先掌握平台默认行为。** 3510 默认不支持 Subnormal，浮点计算中 Subnormal 按 0 处理，涉及 Exp、Ln、Reciprocal、Sqrt、Rsqrt、Div 六个基础 API。带 config 的 API 用模板参数配置：ExpConfig 默认 `ExpAlgo::INTRINSIC`，INTRINSIC 与 PRECISION_1ULP_FTZ_TRUE 都是单指令计算、Subnormal 近似为 0，PRECISION_1ULP_FTZ_FALSE 声明支持 Subnormal 数据计算；config 是 const 引用型模板参数，实参必须 `static constexpr`。不传 config 的 API 与高阶 API 由编译选项 `--cce-ftz` 控制，默认 true。2201 上硬件默认支持 Subnormal、直接调用即可，迁移后行为变化是极值精度失败的常见来源。

**Sqrt、Div 的高精度档。** 3510 上这两个 API 另有 `PRECISION_0ULP_FTZ_FALSE` 档，经 `SqrtConfig`、`DivConfig` 传入；Sqrt 在 3510 上要用保留 UB，与编译选项 `--cce-disable-asc-reserved-ubuf` 冲突，开该选项前先核对。一次排查里把 Sqrt、Div 从默认 INTRINSIC 换到这一档重编重装后，5 个失败用例的 MERE、MARE 与换前逐位相同。先做独立 repro，确认误差能在单次调用里复现，再调整数值配置；换档不是排查的第一步。

**按签名分三类判别。**

| 签名 | 机制 | 典型区间与数值 |
| --- | --- | --- |
| Actual=0，Golden 为有限值（grad×subnormal，如 Golden=2.152225） | exp 输入落 subnormal 区间，默认 INTRINSIC 清零后 grad 乘 0 | fp32 z∈(-104,-87)，exp(-87) 约 8.5e-39 已是 subnormal，FLT_MAX×5.4e-39 约 1.8 |
| sig=1/inf=0，或 inf/inf=NaN 传播成 3.4e38 级大数 | exp 大输入溢出为 inf | fp32 exp 输入 88 附近（数学值 exp(88) 约 1.65e38 未超 fp32 上界，实测路径仍得 inf）；fp16 exp 输入大于 11、bf16 大于 88 溢出 |
| clamp 后 exp 仍吃原始输入，输出 3.403e+38 | clamp 上界取了用户参数 threshold，threshold 可达 3.4e38，与被防的量同源 | threshold 极端值域用例，bx≤threshold 时 min(bx, threshold)=bx，clamp 形同虚设 |

先单独跑失败用例排除跨调用污染。典型观测：`[FAIL] MERE=4.898552e-03 MARE=1.000000e+00 mismatch=2203/441000 nanBoth=0`，最大差异位置 `Golden=2.152225 Actual=0.000000`（z 约 -88，golden 期望 sigmoid(-88)×FLT_MAX 约 2.06）。Actual=0 且量级与 subnormal×grad 吻合时指向数值形式；分支选错的特征是整段错，两者区分开。

**溢出类用固定 50 上界 clamp，与用户参数解耦。**

```cpp
AscendC::Mins<float>(bBx, bBx, 50.0f, count);  // 固定上界，防 exp 溢出
```

exp(50)=5.18e21 距 fp32 上界约两个数量级；|z| 大于 50 时 sigmoid 本就饱和到 0 或 1，clamp 不改变数学结果，只消除 inf 与 NaN 传播路径。实测 16 例溢出类失败清零（总失败 120 降到 58），C++ ST 57/57 无回归，Mins 指令不变、无性能代价。实现形式上还有两点：先 Reciprocal 求 sig 中间量再乘 grad 的写法，sig 为 subnormal 时被清零得 0，改成 Div(g, denom) 直除让结果在常规量级产生；bf16/fp16 的 VF 链用 `g/(1+exp(-cbx))` 形式（Form A），正向与负向都不依赖大 exp，实测把 22 例失败降到 3 例，`exp(cbx)/(1+exp(cbx))` 形式（Form B）在大 threshold 或 g=inf 时正向 exp 先溢出成 inf/NaN。

**subnormal 区间的失配没有等价改写可救。** aten 顺序 `grad*exp(z)/(1+exp(z))` 与除法形式 `grad/(1+exp(-z))` 的失败集不重叠（575/578 与 567/578）：z 极负时前者乘出 subnormal 被清零、除法形式正确收敛；z 极正时前者中间溢出与 aten golden 一致、除法形式反而失配。换 PRECISION_1ULP_FTZ_FALSE 未改善（568 降到 567，推断 Mul 同样对 subnormal 输入清零，未独立隔离验证）。按 golden 的公式顺序实现并接受 subnormal 区间残留，同时在验收前核对 golden 侧是否真的物化了极值语义，避免把 golden 伪影与平台 FTZ 混为一谈。

## 验证与边界

- 全部实测限于 Ascend950PR / CANN 9.0.0-beta.2 的 softplus_v2_grad 排查。fp16 exp 输入上界约 11、bf16 约 88、fp32 约 88.7 来自该环境的实测与溢出分析。
- 3510 默认 subnormal 按 0、config 与 `--cce-ftz` 机制来自官方迁移文档，属文档结论；PRECISION_1ULP_FTZ_FALSE 在 950 上实测未救回 subnormal 失配，且用它硬扛溢出曾导致 RANK_8 模板编译失败，也不解决 g=inf 时 inf 与 NaN 的发散。
- clamp 上界 50 与 Div 直除在 950PR 实测有效，950DT 与 a2/a3 未验证。bf16/fp16 须重新推导上界（fp16 max 约 6.5e4，exp(11.1) 约 6.5e4），不能照搬 50；threshold 取值超过 dtype 的 exp 上界时 Form A 的 exp(-cbx) 也会溢出，须在上游约束取值域或额外 clamp。
- Sqrt、Div 的 `PRECISION_0ULP_FTZ_FALSE` 档只留下一次“换档后结果逐位不变”的实测，它相对默认档的精度收益没有单独量过，不能按“换了就更准”预期。
- exp 输入被 clamp 后，输出在 subnormal 区间与保留 subnormal 的 golden 不再可比，验收口径要先约定，不能事后放容差掩盖。
- 批量用例的值域要覆盖用户参数极端值（0、1、inf、nan、3.4e38），固定小值域的用例测不出 clamp 上界同源这类失败。

## 来源与关联

- 来源：basic_api_migration.md（`ops/ascendc/guides/cross_gen_migration_guide/3510_arch_migration/2201_to_3510_guide/`），支持 3510 默认 FTZ 行为与 config、`--cce-ftz` 的配置方法；exp_intrinsic_ftz_subnormal.md、arch35_sigmoid_z_exp_inf_sig_0.md、softplusv2grad_vf_form_b_exp.md、exp_clamp_upper_bound_must_decouple_from_user_threshold.md（`ops/ascendc/runbooks/precision/`），支持三类判别签名、两种公式顺序的失败集观测、Form A/B 溢出判别与固定 50 clamp 修复；ol_147_a5_subnormal_handling_via_lnconfig_algo_for_ln_sqr.md、st_continuous_run_fail_independent_repro_pass.md（同目录），支持 Sqrt、Div 的 config 名、`PRECISION_0ULP_FTZ_FALSE` 档与换档不改变结果的实测。
- 2201 到 3510 的其他 API 与硬件差异见 [2201 到 3510 的基础 API 与硬件差异](../../migration/arch-differences/diff-a2-950-api-hardware.md)。
- Reciprocal 自身的查表近似精度地板见 [Reciprocal 查表近似与 Tanh 精度地板](intrinsic-ulp-reciprocal-tanh.md)。
