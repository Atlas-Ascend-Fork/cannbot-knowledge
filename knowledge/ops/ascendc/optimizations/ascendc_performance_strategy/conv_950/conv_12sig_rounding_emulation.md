---
type: Optimization
title: "复现参考卷积的 12 有效位输入舍入，解锁快速路径"
description: "仅在目标参考卷积确实转换乘数时，复现其有效位宽和舍入；验证算子数值合同及快路径净收益。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.implementation.synchronization, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/cann/cannbot-skills/blob/120ae95ac453606fe8eb69a5d1662382d30fc315/community/ops/evolution-strategies/references/cards/P147_npu_conv_12sig_rounding_emulation.md
  role: primary
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/conv_12sig_rounding_emulation/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：复现参考卷积的 12 有效位输入舍入，解锁快速路径

> 本文依据 OptLab 固定提交 `da8be857` 整理。证据状态为机制先验。P147 记录的是 910B2C 参考卷积的历史观测。A3、950 的参考实现须分别复验。

> P147 是原始历史案例；OptLab 条目及其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/conv_12sig_rounding_emulation.md)用于回溯整理过程。

## 1. 原理

某些设备的参考卷积实现会先把激活与卷积核转换成固定有效位宽（例如 12 个有效位、round-to-nearest-even）的表示，再做 fp32 乘累加。当优化路径改为向量复算卷积、或在 Host 侧预计算卷积输入时，如果不同步这个输入转换，就会留下约 1e-3 量级的系统性偏差；这类偏差在相对误差桶的 verifier 下会让特定卷积核尺寸的 case 精度失败，从而使本来更快的路径无法交付。

解决不是退回慢路径，而是在数据进入卷积前逐位复现参考的输入量化：只对参考实际转换的激活或权重复现其位宽和舍入规则。匹配输入表示后仍须核对乘累加精度、累加顺序和输出转换；只有满足算子的数值合同才允许切换。注意只对「参与乘法的量」做转换：conv bias、BN 的 gamma/beta 等尾部标量不是 conv 乘数，应保持 fp32 精确。

反事实：不做输入转换时，快速路径与参考在输入域就差一个量化，误差随卷积核尺寸与通道数放大；做了之后，误差回到累加顺序的量级。

边界：这是为性能路径服务的精度对齐策略，不是通用数值优化。它只在「参考实现本身使用该量化」时成立；若参考是精确 fp32，做 12-sig 舍入反而引入误差。有效位宽、舍入模式（RNE/截断）和是否作用于权重都必须以目标平台实测为准；零值必须保持为零（`RoundTo12Sig(0)==0`），padding 区域才不需要特判。

## 2. 性能问题模式

- 自写向量卷积或 Host 预计算卷积已明显快于基线，但 verifier 在特定 kernel 尺寸（如 3×3）的大通道 case 上稳定超相对误差桶，误差量级约 1e-3。
- 输出 shape 正确、无 NaN、误差不随随机种子消失；调整累加顺序不能解决。
- 精度失败迫使团队回退到慢路径，性能收益无法交付。
- 同一算子的非卷积部分精度正常，只有卷积乘数相关路径偏差。

反向判据：参考实现不使用输入量化，或误差不能归因于乘数表示差异时，不启用该转换。验收阈值只用于判定结果是否满足算子合同。

## 3. 正确性红线

- 有效位宽、舍入模式与作用对象必须按目标平台参考实现核对；不能把源案例的 12 位当作通用常数。
- 只转换 conv 乘数；bias、BN 参数、后处理标量保持原精度，避免引入额外偏差。
- 零、次正规数与符号必须正确处理：`RoundTo12Sig(0)==0`，负值保留符号，次正规数行为按参考实测确认，零保持为零。
- 转换必须确定性、可复现；Host 与设备路径使用同一规则。
- halo/padding 区域的零不受转换影响，不需要特殊分支，但必须验证。
- 精度对齐后仍需覆盖大通道、奇偶 kernel 尺寸、边界像素和尾块。

## 4. 泛化条件

适用：

- 自写向量卷积或 Host 预计算 conv 输入，且需要对齐 NPU 参考卷积的数值行为。
- 参考卷积确实在输入侧做固定有效位量化。
- 有对照证据表明输入表示差异是主要误差来源。

不适用 / 需退回：

- 参考实现是精确 fp32，不做输入量化。
- 误差主因是累加顺序或输出转换，而非输入表示。
- 目标平台的有效位宽/舍入规则无法确认。

直接用向量指令计算卷积时，先确认参考乘数的输入表示，再用本条匹配所需的舍入规则。与 [native_fp32_cube_single_pass](../cv_950/native_fp32_cube_single_pass.md) 的分流：后者处理矩阵乘的精度模式；本条处理卷积参考实现的输入量化复现。与 [guarded_hf32_cube_mode（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/guarded_hf32_cube_mode/strategy.md) 的分流：后者用近似模式换吞吐；本条是让另一条路径的数值与参考对齐。

## 5. 实施步骤

1. 用敏感 case（大通道、3×3 等）确认误差量级与超桶模式，排除累加顺序与输出转换。
2. 实测目标平台参考卷积的输入转换：有效位宽、舍入模式、作用对象。
3. 在卷积乘数进入计算前实现等价转换；bias/BN 等标量不转换。
4. 验证正负零、舍入中点、跨指数进位、次正规与 padding 区域；合同包含 Inf 或 NaN 时一并检查。
5. 逐 case 对比参考输出，确认误差回到累加量级。
6. 在精度通过后重新测量快速路径的端到端收益。

## 6. LLM 前置问题

参考卷积是否在输入侧做量化、位宽与舍入模式是什么？误差是否只在卷积乘数相关路径出现？bias/BN 是否被误转换？零与 padding 如何处理？精度通过后快速路径的收益是否仍然成立？

## 7. 验收标准

敏感 case 的相对误差回到累加量级并通过 verifier；快速路径的端到端收益可交付；零、负值、次正规、边界像素与大通道全部覆盖。参考行为无法确认、出现数值回归或转换成本抵消收益时，恢复原派发路径。

## 检索卡（短卡）

动作：在参考卷积的乘数输入侧复现已确认的有效位舍入。
适用：已确认参考卷积进行乘数量化，且输入表示差异是精度失败主因。
限制：只作用于参考路径实际转换的乘数。位宽、舍入、次正规数和特殊值行为按目标参考验证。
范围：卷积乘数输入表示与参考对齐。
检索词：conv_12sig_rounding_emulation、precision_tier_selection、precision_conversion_overhead、generic_path_penalty、numerical_equivalence、kernel_duration、stage_time_share。
机会：优化路径在大通道等敏感用例中出现可归因于输入表示的偏差。
代价：多出转换开销；参考路径不做该转换时会引入额外误差。
