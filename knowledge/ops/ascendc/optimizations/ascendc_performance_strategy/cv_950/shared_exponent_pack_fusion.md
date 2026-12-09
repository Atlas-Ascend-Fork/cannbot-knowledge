---
type: Optimization
title: "MX shared exponent、倒数与 Cast/Pack 的单条寄存器数据流融合"
description: "MX 低比特格式需要组内共享指数：统计共享指数、构造倒数 scale、缩放与特殊值修正、最后 Pack。分步 API 会让每步中间结果落 UB，且易在边界丢失特殊值语义。把 shared-exponent 构造、倒数、特殊值修正与低比特 Pack 组织成一条寄存器数据流，只在首尾访存。边界是 Inf/NaN/0、RNE tie、lhs/rhs interleave 与最终存放属于同一精度单元，不能拆开近似或用通用 log2/pow 替换；E8M0 物理表示须由目标工具链 probe 确认。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.precision, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/a5/shared_exponent_pack_fusion/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：MX shared exponent、倒数与 Cast/Pack 的单条寄存器数据流融合

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/shared_exponent_pack_fusion.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

MX 低比特格式把一组元素共享一个指数：需要先统计组内最大指数/共享指数，构造倒数 scale，对元素做缩放与特殊值修正，最后 Pack 成低比特并放到目标位置。若按步骤分别用独立的向量/数学 API 实现，每步都会产生中间 UB 写读，且容易在步骤边界丢失特殊值语义。

改造是把 shared-exponent 构造、倒数 Scale、特殊值修正和低比特 Pack 组织成一条寄存器数据流：中间值留在寄存器，按固定顺序完成指数提取、归一化、舍入与打包，只在首尾发生片上访存。

反事实：分步实现时，指数统计、倒数、缩放、Pack 各有中间结果落 UB；融合后中间值不落 UB，指令间的数据依赖也更短。

边界：Inf/NaN/0、RNE tie、lhs/rhs interleave 与最终存放位置属于同一个精度单元，不能拆开各自近似；不能用通用 `log2`/`pow` 直接替换共享指数的位级构造。源实现是 arch35 annotated excerpt、构建 unverified，编码的物理表示（尤其 E8M0 的 1.0）必须用绑定目标 CANN/编译器/tensor API 的 probe 确认，不能把某次 probe 的字节写成跨版本常量。

## 2. 性能问题模式

- 时间线上 MX 编码被拆成多段，每段之间有 UB 写读。
- 指数统计与缩放/打包分离，中间结果只被下一步消费。
- 特殊值修正散落在多个步骤，边界处出现语义漂移。
- Pack 前的中间数据格式与目标存放位置不一致，需要额外重排。

反向判据：组内元素很少或编码不是热点，融合收益有限；特殊值语义无法在一条流中保持时不能融合。

## 3. 正确性红线

- Inf/NaN/0 的行为必须逐项定义并验证；0 的指数、符号与 Pack 结果不能靠通用数学近似。
- RNE tie 的舍入必须与参考一致；不能在不同步骤用不同舍入。
- lhs/rhs interleave 与最终存放位置必须与消费端布局一致；Pack 顺序错误会静默产生错值。
- E8M0 等编码的物理表示必须由目标工具链 probe 确认；不能硬编码跨版本字节。
- 共享指数的组边界必须冻结；组内元素不能跨组共享指数。
- 寄存器内的中间精度与最终低比特舍入必须与 Golden 一致。
- 融合不能改变缩放因子的倒数语义（除零、次正规、饱和）。

## 4. 泛化条件

适用：

- MX 低比特编码是热点，且组内共享指数的构造/缩放/Pack 可放在一条数据流。
- 特殊值、RNE、interleave 与存放位置可冻结。
- 目标工具链支持所需位级操作与 Pack。

不适用 / 需退回：

- 编码不是热点或组很小。
- 特殊值语义必须跨阶段分别处理。
- 目标工具链的编码表示未确认。
- 消费端布局要求额外的跨块重排。

与 [per_token_quant_single_pass_ub_gate](per_token_quant_single_pass_ub_gate.md) 的分流：后者是 per-token scale 的量化输出；本条是 MX 共享指数的编码与打包。与 [result_pipe_cast_direct（A3）](../cv_a3/result_pipe_cast_direct.md) 的分流：后者优化结果 Cast 的直通；本条把指数构造、倒数、特殊值与 Pack 合成一条流。与 [vector_instruction_fill_and_fold（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/vector_instruction_fill_and_fold/strategy.md) 的分流：后者填充向量指令空隙；本条改变编码数据流的组织。

## 5. 实施步骤

1. 冻结组边界、共享指数规则、特殊值、RNE 与 interleave/存放布局。
2. 用目标工具链 probe 确认 E8M0 等编码的物理表示。
3. 把指数构造、倒数、缩放、特殊值修正与 Pack 组织成一条寄存器数据流。
4. 只在首尾做片上访存，保持中间值在寄存器。
5. 覆盖 Inf/NaN/0、RNE tie、组边界、lhs/rhs 与尾组。
6. 与参考编码逐字节对比，测量 UB 流量、指令数与端到端。

## 6. LLM 前置问题

共享指数的组边界与规则是什么？Inf/NaN/0、RNE tie 与 interleave 如何定义？E8M0 的物理表示是否已 probe？Pack 的目标布局是什么？哪些步骤必须保持在同一精度单元？

## 7. 验收标准

MX 编码的中间 UB 往返消失，端到端改善；编码结果与参考逐字节一致；特殊值、RNE、组边界、尾组与 interleave 全部覆盖；编码表示与目标工具链一致。若特殊值无法在单流中保持，拆分并记录边界。

## 检索卡（短卡）

动作：MX shared exponent、倒数与 Cast/Pack 的单条寄存器数据流融合。
适用：MX 低比特编码是热点，且组内共享指数的构造/缩放/Pack 可放在一条数据流。
限制：Inf/NaN/0 的行为必须逐项定义并验证；0 的指数、符号与 Pack 结果不能靠通用数学近似。
范围：MX 量化尾段的共享指数、倒数及寄存器打包。
检索词：shared_exponent_pack_fusion、operation_fusion、intermediate_traffic、precision_conversion_overhead、scalar_overhead、cast_cost_share、vector_instruction_count、kernel_duration。
机会：时间线上 MX 编码被拆成多段，每段之间有 UB 写读。
代价：RNE tie 的舍入必须与参考一致；不能在不同步骤用不同舍入。
