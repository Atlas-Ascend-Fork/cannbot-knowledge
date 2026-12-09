---
type: Optimization
title: "缓存只依赖完整输入契约的描述符派生状态"
description: "复用由完整输入键决定的不可变 Host 描述符，按冷热调用验证净收益。"
tags: [task.optimization, topic.implementation.pipeline, topic.tiling, topic.implementation.synchronization, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/host_descriptor_derived_state_cache/strategy.md
  role: supporting
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/host_tiling_exact_key_cache/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：缓存只依赖完整输入契约的描述符派生状态

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/matmul_host_fixed_overhead_elision.md#L9)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

只缓存可证明由完整配置决定的 Host Tiling 结果或派生描述符。重复调用命中时复用已完整构造的不可变对象，仍为本次调用装配地址和状态。

## 2. 性能问题模式

高频调用反复为同一配置推导 tiling 或描述符。先在 Host 采集中拆出求解和组装开销，同时记录配置分布。只复用可分离的派生字段。操作数预打包后的数据缓冲有独立的内容键和生命周期。

## 3. 正确性红线

键覆盖会影响派生结果的 shape、stride、dtype、布局、转置、设备或上下文、精度与量化属性、描述符 ABI 和实现版本。哈希只用于定位，命中仍需比较完整键。仅发布构造成功的不可变对象。配置变化时重建，淘汰后等待所有在途引用结束再销毁。

按调用装配动态 shape 片段、workspace 与数据地址。缓存项不得包含会被本轮修改的状态或只在原上下文有效的句柄。保留原来的清零、launch 和同步合同。

## 4. 泛化条件

配置重复，Host 侧派生成本可测，且所有影响输出的输入能纳入完整键。配置高度离散或结果含无法安全分离的在途状态时，使用原派生路径。

## 5. 实施步骤

1. 逐字段列出派生结果的输入，拆分共享派生字段和调用私有字段。
2. 用完整配置作键。构造成功后发布不可变结果，命中后按本轮参数装配调用私有字段。
3. 明确 ABI、实现或上下文变化时的失效条件，为还在使用旧对象的调用保留有效引用。

## 6. LLM 前置问题

哪些字段改变 tiling 与描述符，哪些只绑定本次调用？缓存值是否持有可变对象或上下文句柄？谁负责并发发布和末次使用后的回收？

## 7. 验收标准

逐字段比较缓存开关两侧提交给设备的参数，并核对输出与完成语义。覆盖冷首调、热命中、同 shape 不同 stride、版本切换和并发淘汰，分别记录派生、查找与锁开销、常驻空间和端到端时间。无法建模完整键或收益不稳定时恢复原派生。

## 检索卡（短卡）

动作：以完整配置键发布并复用不可变的 Host Tiling 结果或派生描述符。
适用：调用配置重复且派生成本可测，派生结果与本轮地址和临时状态可分离。
限制：完整键比较，逐次装配私有状态，在途引用结束后才能回收。
范围：Host Tiling 求解与描述符派生。
检索词：host_descriptor_derived_state_cache、host_tiling_exact_key_cache、tiling、ABI、缓存键、失效。
机会：热命中省去重复的 Host 求解和描述符构造。
代价：键构造、查找与锁成本及常驻空间，低命中率时可能更慢。
