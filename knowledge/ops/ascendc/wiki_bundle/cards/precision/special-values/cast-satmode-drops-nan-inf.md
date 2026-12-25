---
title: Cast 饱和丢 NaN 与 Inf：fp16 饱和成 65504、hifloat8 映射 0x00
summary: 950 上高层 Cast 与底层 Reg::Cast 对 b16 与 fp32 互转一律带 SatMode::SAT，fp16 的 NaN、Inf 在第一次 Cast 就被饱和成 65504，castTrait 调参救不回来，只能在原始 b16 位上检测指数位直写 NaN/Inf 位模式。fp32 转 hifloat8 的 SAT cast 是有限格式：NaN 映射为 0x00、inf 饱和到 ±32768，golden 必须按同一语义编码。
use_when:
  - fp16 用例期望 NaN 或 inf，actual 是 65504.000000 或 65536.000000
  - 输入含 NaN 时 fp32 转 hifloat8 路径字节级比对失败，golden 得 0x80 而 device 得 0x00
  - castTrait 已改成 SatMode::NO_SAT，输出仍然饱和
platforms: [950]
exec_model: [simd, regbase]
scope: [kernel]
tags: [domain/precision, domain/compute-vector, symptom/precision-mismatch, symptom/wrong-result, mechanism/saturation, mechanism/nan-propagation, technique/bit-exact-compare, api/Cast, api/CastTrait, api/NO_SAT]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/cast_satmode_sat_fp16_nan_inf.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/hifloat8_satmode_sat_cast_nan_0x00.md
---

# Cast 饱和丢 NaN 与 Inf：fp16 饱和成 65504、hifloat8 映射 0x00

## 适用条件

- kernel 计算链含 fp16/bf16 与 fp32 互转、或 fp32 转 hifloat8 量化，输入可能含 NaN/Inf 或中间结果可能溢出时。
- fp16 饱和与四条失败路线实测于 Ascend 950（dav-3510），CANN 9.1.0，euclidean_norm 类归约链；hifloat8 的 NaN 到 0x00 映射实测于 Ascend950PR_957b 的量化算子（CANN 版本来源未注明）。castTrait 硬编码结论读自 CANN 9.1.0 头文件。
- int32 dtype 不经 b16 Cast，不受此限。a2/a3 的实现路径与 950 同源，推断同构，未验证。

## 要点

**先认饱和指纹。** fp16 用例期望 NaN 或 inf，actual 落在 65504（fp16 最大有限值）或 65536，就是 Cast 饱和。机制：高层 `AscendC::Cast` 对所有 b16 与 fp32 互转的 castTrait 硬编码 SatMode::SAT，底层 Reg::Cast 指令同样饱和，头文件原文为：

```cpp
static constexpr Reg::CastTrait castTrait = {
    Reg::RegLayout::ZERO, Reg::SatMode::SAT, Reg::MaskMergeMode::ZEROING, roundMode};
```

NaN 与 Inf 的信息在第一次 b16 转 fp32 时就丢掉；后续再溢出（如输入 60000 平方求和、开方得约 65536）cast 回 fp16 时二次饱和到 65504。

**castTrait 调参救不回来，四条路线都实测过。**

| 尝试路线 | 结果 |
| --- | --- |
| NO_SAT 的 castTrait（{ZERO, NO_SAT, ZEROING, CAST_RINT}） | 硬件不尊重 NO_SAT，输出仍 65504 |
| 默认 castTrait（MaskMergeMode::UNKNOWN） | 编译报不支持，必须 ZEROING 或 MERGING |
| CANN 参考 castTraitB16ToB32、castTraitB32ToB16 | b16 转 fp32 仍不保留 NaN，指令层无视 NO_SAT 与 UNKNOWN |
| 事后 Compare(等于 65504) 加 Select 写 NaN 位模式 | 65504 是合法有限值无法区分；NaN 标记位在第一次 Cast 已丢 |

需要 NaN/Inf 传播时绕开 Cast：在 b16 原始位上检测指数位 0x1F，直接把 fp16 的 NaN/Inf 位模式写到输出，不经 b16 与 fp32 的转换。

**hifloat8 的 SAT cast 把 NaN 变成正零。** fp32 转 hifloat8 常见的 castTrait 写法 {RegLayout::ZERO, SatMode::SAT, MaskMergeMode::ZEROING, RoundMode::CAST_ROUND} 是有限格式语义：溢出与 ±inf 饱和到最大有限幅值 ±32768，NaN 映射为 0x00（正零）。en_dtypes 的 `.astype(HIF8)` 走 NaN 传播语义，输出 NaN/负零码 0x80。同一 NaN 输入两边编码出不同字节，字节级比对必失败。

判别用全 NaN 输入对照：把输入区间设为 (nan, nan) 跑比对，HiFloat8 路径失败而同输入的 MX-FP8、Normal 路径通过，即收敛到这条 cast 路径的语义分歧，而非通用 NaN 输入问题；同输入其他模式通过只说明它们的 NaN 处理恰好与 golden 一致，不能反推输入不是 NaN。golden 侧处理：写 hifloat8 golden 前先确认 device cast 的 SatMode，SAT 时按 NaN 变 0、inf 变最大有限值编码，直接 `.astype(HIF8)` 会与 device 分歧；不要放宽容差绕过 0x80 与 0x00 的字节差异，那会掩盖 golden 缺陷。

## 验证与边界

- fp16 的 NaN、+Inf、输入 60000 全溢出三条用例在全部 castTrait 调参尝试后仍失败，最终 8/11 通过、3 条标记为硬件限制，未放宽测试容差（dav-3510，CANN 9.1.0）。
- castTrait 硬编码读自 CANN 9.1.0 的 kernel_operator_vec_vconv_impl.h 与 reg_compute/dav_3510/kernel_reg_compute_vec_vconv_impl.h；参考 castTrait 读自 asc/impl/adv_api/detail/common/common.h，属头文件证据。
- hifloat8 的 NaN 到 0x00 与 golden 0x80 的分歧是 950 上单算子的单次观测，不外推为 SatMode::SAT 的固定版本契约；非 SAT 的 hifloat8 路径与 HiFP4 路径未验证。
- 若后续 CANN 版本让 NO_SAT 在硬件上真正生效，调参救不回来的结论要先重测再引用。
- a2/a3 平台推断同构，未上板验证。

## 来源与关联

- 来源：cast_satmode_sat_fp16_nan_inf.md、hifloat8_satmode_sat_cast_nan_0x00.md（`ops/ascendc/runbooks/precision/`）。前者支持饱和指纹、四条失败路线与绕开 Cast 的出路；后者支持 hifloat8 的 0x00 映射、en_dtypes 0x80 分歧与全 NaN 判别探针。
- ACL 转换与 bf16 标量通路丢 NaN 的另一类形态见 [fp16 与 bf16 转换丢 NaN 位模式](fp16-nan-payload-conversion.md)。
- 量化链里饱和的正确用法与容差内压缩见 [量化输出 cast 链](../conversion-and-rounding/quantization-cast-chains.md)。
- golden 复刻 kernel 量化与舍入语义的总原则见 [golden 要复刻 kernel 语义](../verification/golden-must-replicate-kernel-semantics.md)。
