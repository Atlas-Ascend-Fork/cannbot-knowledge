---
type: Optimization
title: 跨调用缓存不变操作数的预打包结果
description: "缓存跨调用不变的预打包结果，检查布局键、失效、跨流发布和回收时序。"
tags:
- task.optimization
- topic.memory
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/cross_call_prepack_cache/strategy.md
  role: supporting
created_at: '2026-12-01T09:17:00Z'
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：跨调用缓存不变操作数的预打包结果

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/cross_call_prepack_cache.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

重复预打包、转置或格式转换位于关键路径时，跨调用保留由不变输入派生的只读缓冲。热命中省去实际被跳过的转换、发射或复制，消费 kernel 本身可以保持原时长。

## 2. 性能问题模式

调用反复使用同一版本的权重、Scale、Bias 或索引表，并能记录决定打包字节的完整配置。官仓的 [P131 权重预打包缓存](../../../../../contrib/ascendc/optimizations/evolution_strategies/cards/p131_weight_repack_lru_cache.md) 给出同流权重案例。本卡的扩展点是其他不变操作数以及多流消费的发布和回收合同，需先验证目标框架支持。

## 3. 正确性红线

- 键包含稳定对象身份、可覆盖所有写入的版本或内容身份、shape、实际 stride 和视图偏移、dtype、源/目标布局、设备及打包配置。版本无法覆盖别名、外部更新时旁路，不以裸地址代替身份。
- 缓存条目持有输入和派生缓冲的有效所有权。发布须等待打包完成，跨流消费通过合法事件建立可见性；逐流私有是备选。淘汰仅移除查找入口，所有已发出的消费者结束后才能释放实际空间。
- 输入更新或设备/配置切换触发失效。冷启动、分配失败、版本不可靠或容量不足时用原预打包路径。

## 4. 泛化条件

预打包反复执行且能证明输入版本、布局和设备配置不变。

## 5. 实施步骤

列出影响打包字节的字段和覆盖所有写入的版本来源；先构造按完整键查找的只读缓存，再给在途调用保留引用并处理失效与淘汰。

## 6. LLM 前置问题

原地写入和别名写入是否都会令键失效？淘汰后由谁持有设备缓冲？

## 7. 验收标准

对照无缓存的打包输出，覆盖原地更新、视图、指针复用、多流并发以及淘汰在途条目。分别记录冷首调、稳态命中、未命中、实际跳过的转换数、常驻峰值和端到端耗时。仅在精度无回归、资源预算内且代表性复用率稳定获益时启用，否则关掉缓存并按原生命周期处理在途条目。

## 检索卡（短卡）

动作：对跨调用不变输入保留已完成的预打包缓冲。
适用：预打包反复执行且能证明输入版本、布局和设备配置不变。
限制：版本失效与所有权完整；跨流消费须等待发布，回收须等最后读者结束。
范围：派生缓冲缓存，保留消费 kernel。
检索词：cross_call_prepack_cache、预打包、版本、失效、跨流可见性。
机会：同一打包输入反复命中，转换或发射占端到端可测比例。
代价：增加冷启动、常驻显存与事件或锁的成本。
