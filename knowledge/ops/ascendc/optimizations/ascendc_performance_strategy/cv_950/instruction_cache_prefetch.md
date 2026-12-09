---
type: Optimization
title: "按入口热点预加载指令缓存"
description: "有目标取指停顿证据时，在合法热点位置试验指令预加载。"
tags: [task.optimization, topic.implementation.pipeline, topic.memory, topic.programming_model.execution_unit.scalar]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/instruction_cache_prefetch/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：按入口热点预加载指令缓存

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/instruction_cache_prefetch.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

大入口或模板化 kernel 的代码体积可能超过指令缓存容量，执行到冷区时出现取指停顿：计算指令本身不慢，但指令取不进来，流水出现空隙。若入口热点固定、冷区可预测，可以在进入热点前预加载指令缓存，把取指停顿提前到还有独立工作可掩盖的位置。

改造是：在已有取指停顿证据的前提下，对入口/模板评估 I-cache 预加载，控制预加载的范围（只覆盖热点路径，而不是整个二进制）与时机（在有工作可重叠的位置发起）。

反事实：不预加载时，首次进入冷区要等指令取入；预加载后，取指与前置工作重叠，冷区停顿缩短。

边界：大函数或低利用率并不证明 I-cache miss。必须先有目标取指证据（时间线上的取指停顿、反汇编代码体积、热点分布），再做 A/B。源卡片的具体预取长度和收益不能继承到新模板；预加载本身也占指令带宽与时间，范围过大或时机不对会变慢。跨代平台的指令缓存组织不同，结论必须重新验证。

## 2. 性能问题模式

- 时间线上入口或模板首次执行时出现无法用数据依赖解释的停顿。
- 反汇编显示热点路径代码体积大，或热点分散在多个区域。
- 预加载后停顿缩短，总时不回归。
- 低利用率或大函数同时出现，但未必有取指停顿（需证据排除）。

反向判据：时间线没有取指停顿，或代码体积远小于指令缓存，则本条不适用。

## 3. 正确性红线

- 预加载只影响性能，不得改变任何数据或控制语义。
- 预加载范围必须覆盖真实热点，不能覆盖未执行代码而挤掉热点。
- 预加载时机必须在有独立工作可重叠的位置；不能在关键依赖链上插入。
- 核对目标 SDK 和核类型支持的 API、长度单位与合法范围。仓内 [ICachePreLoad](../../../apis/simd_api/basic_api/cache_control/i_cache_pre_load_isasi.md) 的接口原型只接收长度；不要假设可以传任意热点地址。
- 预加载不能越界访问代码段；范围与入口地址必须合法。
- 跨代平台必须重新验证，不能沿用源平台的预取长度与收益。

## 4. 泛化条件

适用范围限于 Ascend C C API 的指令预加载路径。按该接口要求核对代码地址、范围、调用时机和真实热点，预加载成本计入端到端。参见[指令预加载合同](../../../apis/simd_api/c_api/cache_ctrl/asc_icache_preload.md)。

适用：

- 有目标取指停顿证据的大入口/模板 kernel。
- 热点路径可识别、可预测。
- 目标平台支持合法的预加载接口。

不适用 / 需退回：

- 无取指停顿证据。
- 代码体积小且目标证据显示无显著取指停顿。
- 热点动态变化、无法预测。
- 目标平台/编译器不支持该接口。

与 [stage_issue_order_reschedule](stage_issue_order_reschedule.md) 的分流：后者处理数据/流水停顿；本条处理取指停顿。与 [compiletime_matmul_tiling_specialization（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/compiletime_matmul_tiling_specialization/strategy.md) 的分流：后者用编译期特化减少运行时分支与代码路径；本条在代码已存在时预取指令。与 [vf_chain_split_dual_issue](../vec_950/vf_chain_split_dual_issue.md) 的分流：后者处理依赖链；本条处理指令供给。

## 5. 实施步骤

1. 在时间线/反汇编上确认取指停顿与热点分布，排除数据依赖解释。
2. 核对目标平台预加载接口、范围与时机语义。
3. 只对热点路径实施预加载，选择可重叠的位置。
4. 做 A/B：预加载前后停顿、总时、代码体积与 I-cache 行为。
5. 在本目标覆盖冷启动、热调用及不同模板实例。迁移到其他平台时重新验证接口和计数。
6. 若收益不稳定或为负，移除预加载并记录平台差异。

## 6. LLM 前置问题

是否有目标取指停顿证据、而非数据依赖？热点路径的代码体积与分布如何？目标平台支持什么预加载接口、范围与时机？预加载会不会挤掉热点或占用关键路径？跨代是否仍成立？

## 7. 验收标准

取指停顿缩短、端到端改善且不回归；语义与输出完全不变；冷启动、重复调用与多模板实例覆盖；跨代平台单独验证。若无停顿证据或收益不成立，不启用预加载。

## 检索卡（短卡）

动作：按目标指令预取 API 的位置和长度约束预加载热点。
适用： Ascend C C API 的指令预加载路径。
限制：合法代码范围、长度单位和核类型；按签名区分带地址和只带长度接口。
范围：同一热点路径的取指，保持计算和控制语义。
检索词：instruction_cache_prefetch、ICachePreLoad、I-cache、取指停顿。
机会：冷启动的取指等待可与独立工作重叠。
代价：预取占用时间与缓存，取错热点可能驱逐有用代码。
