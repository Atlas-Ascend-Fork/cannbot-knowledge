---
type: Optimization
title: "热点长函数取消内联以压缩取指足迹"
description: "仅调整已确认膨胀热点的长函数内联边界；不同时切分 kernel、改参数或增加预取。"
tags: [task.optimization, topic.implementation.pipeline, topic.implementation.synchronization, topic.memory, topic.programming_model.execution_unit.scalar]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/scalar_and_icache_footprint_trim/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：热点长函数取消内联以压缩取指足迹

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/scalar_and_icache_footprint_trim.md#L6)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅调整已确认膨胀热点的长函数内联边界；不同时切分 kernel、改参数或增加预取。

## 2. 性能问题模式

本策略对应的候选瓶颈模式：instruction_overhead。这些是来源覆盖的候选症状，不证明当前原因成立。先用当前采集产物定位对应的源码位置；若症状来自其他独立原因，按实际原因选择策略。

## 3. 正确性红线

- 按场景专用化后必须保持输出等价；每一分支都要有覆盖测试，不得因分流遗漏组合。
- 既有场景标识的语义与取值不得改变——存量调优数据与缓存依赖它。
- 拆分二进制不得引入额外同步或访存开销，也不得破坏符号可见性。
- 取消内联只对多处调用的长函数生效，且不得因此改变调用语义或栈行为。
- 减小代码体积或抽取公共函数可能因调用、栈和常量传播变化而劣化；须同时量取指缺失、热点指令和目标 kernel 及整体验收时间，不能按体积降幅推定收益。

## 4. 泛化条件

- 反汇编显示高频调用点内联了较长函数，热循环重复携带相同代码，且取指缺失或指令缓存等待位于关键路径。
- 拆回调用后会引入比取指损失更大的调用开销，或破坏目标编译器要求的内联、寄存器保活和同步时，保留原内联边界。

## 5. 实施步骤

1. 绑定当前基线、采集和源码位置，确认实际原因与本策略核心动作对应。
2. 将本策略核心动作映射到目标代码/API：仅调整已确认膨胀热点的长函数内联边界；不同时切分 kernel、改参数或增加预取。
3. 仅实现本条和保证正确性必需的联动，固定其他独立开关；保留原路径用于对照和回退。
4. 在边界 case 上验证覆盖、精度与生命周期，再采集直接观测量：code_size, instruction_cache_miss, kernel_duration；这些观测量需结合具体改法选择，不能只报总时。
5. 使用同一正式口径比较目标耗时与噪声，逐项记录实现偏差、未知项和回退；组合试验另立记录。

## 6. LLM 前置问题

哪一段指令在多个热调用点重复？分别记录指令体积、取指等待和调用开销。改变边界后，异常分支和局部状态的读写仍等价吗？

## 7. 验收标准

固定输入、设备与工具链，只切换本卡动作做基线对照；直接观测 `code_size, instruction_cache_miss, kernel_duration`（对应瓶颈 `instruction_overhead`）及端到端耗时，并验证尾块、边界 shape 与数值精度无回归。

该策略来自机制文档先验，来源于源库实际算子优化案例整理，迁移到新算子时须按正文边界复核；若直接指标未改善或任一正确性/精度项不通过，应回退基线。源库硬件分类不等于本卡已验证的平台。

## 检索卡（短卡）

动作：仅调整已确认膨胀热点的长函数内联边界；不同时切分 kernel、改参数或增加预取。
适用：反汇编显示高频调用点内联了较长函数，热循环重复携带相同代码，且取指缺失或指令缓存等待位于关键路径。
限制：只调整热调用链的内联边界，保持调用 ABI、状态更新和异常语义。
范围：设备 Scalar 热调用链的内联与指令缓存足迹。
检索词：scalar_and_icache_footprint_trim、instruction_footprint_reduction、instruction_overhead、code_size、instruction_cache_miss、kernel_duration。
机会：采集定位到 instruction_overhead 位于关键路径，且可通过 code_size、instruction_cache_miss、kernel_duration 直接验证改善。
代价：恢复函数调用可能增加栈、参数传递或削弱常量传播，取指节省覆盖不了这些成本时回退。
