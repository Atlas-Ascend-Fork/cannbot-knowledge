---
type: Optimization
title: "按值传递或局部缓存以消除指针别名访问链"
description: "仅改已证明等价的指针访问/传参方式，检查更新与别名语义；不同时拆结构体。"
tags: [task.optimization, topic.implementation.pipeline, topic.implementation.synchronization, topic.precision, topic.memory, topic.programming_model.execution_unit.scalar]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/scalar_pointer_alias_chain_elision/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：按值传递或局部缓存以消除指针别名访问链

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/scalar_loadstore_spill_elimination.md#L45)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅改已证明等价的指针访问/传参方式，检查更新与别名语义；不同时拆结构体。

## 2. 性能问题模式

本策略对应的候选瓶颈模式：scalar_overhead。这些是来源覆盖的候选症状，不证明当前原因成立。先用当前采集产物定位对应的源码位置；若症状来自其他独立原因，按实际原因选择策略。

## 3. 正确性红线

- 有别名写入、状态更新或地址可观察语义时，保留原引用及读写时机。


## 4. 泛化条件

- 高频解引用最终读取的是一段生命周期内不变的参数，且已证明调用链没有别名写回或外部观察地址。
- 被调方写回、别名修改或读取可变外部状态时，保留原引用和加载时机。

## 5. 实施步骤

1. 绑定当前基线、采集和源码位置，确认实际原因与本策略核心动作对应。
2. 将本策略核心动作映射到目标代码/API：仅改已证明等价的指针访问/传参方式，检查更新与别名语义；不同时拆结构体。
3. 仅实现本条和保证正确性必需的联动，固定其他独立开关；保留原路径用于对照和回退。
4. 在边界 case 上验证覆盖、精度与生命周期，再采集直接观测量：scalar_instruction_share, load_store_count, kernel_duration；这些观测量需结合具体改法选择，不能只报总时。
5. 使用同一正式口径比较目标耗时与噪声，逐项记录实现偏差、未知项和回退；组合试验另立记录。

## 6. LLM 前置问题

哪条路径可能写回字段或观察对象地址？按值改造后返回值和后续读取是否一致？反汇编里的重复取值是否消失？

## 7. 验收标准

固定输入、设备与工具链，只切换本卡动作做基线对照；直接观测 `scalar_instruction_share, load_store_count, kernel_duration`（对应瓶颈 `scalar_overhead`）及端到端耗时，并验证尾块、边界 shape 与数值精度无回归。

该策略来自机制文档先验，来源于源库实际算子优化案例整理，迁移到新算子时须按正文边界复核；若直接指标未改善或任一正确性/精度项不通过，应回退基线。源库硬件分类不等于本卡已验证的平台。

## 检索卡（短卡）

动作：仅改已证明等价的指针访问/传参方式，检查更新与别名语义；不同时拆结构体。
适用：高频解引用最终读取的是一段生命周期内不变的参数，且已证明调用链没有别名写回或外部观察地址。
限制：有别名写入、状态更新或地址可观察语义时，保留原引用及读写时机。
范围：设备 Scalar 参数访问的指针解引用与局部值复用。
检索词：scalar_pointer_alias_chain_elision、scalar_work_reduction、scalar_overhead、scalar_instruction_share、load_store_count、kernel_duration。
机会：采集定位到 scalar_overhead 位于关键路径，且可通过 scalar_instruction_share、load_store_count、kernel_duration 直接验证改善。
代价：局部值跨更长范围保活可能增加寄存器与 spill，按调用链确认载入次数和写回等价性。
