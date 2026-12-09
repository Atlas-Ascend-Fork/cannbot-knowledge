---
type: Optimization
title: 按目标设备 L0 容量约束 MatMul 分块
description: "按各 L0 空间的实际字节预算筛选合法 tile，无可证合法组合时回退或失败。"
tags:
- task.optimization
- topic.tiling
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/l0_capacity_runtime_guard/strategy.md
  role: supporting
created_at: '2026-12-01T09:17:00Z'
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：按目标设备 L0 容量约束 MatMul 分块

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/l0_capacity_runtime_guard.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

Matmul 的 host tiling 常在编译期或模板里写死 L0A/L0B/L0C 的尺寸假设，据此选择 baseM/baseN/baseK 与缓冲份数。换到 L0 更小的芯片形态时，同一组参数会让 `InitBuffer` 超出实际容量，表现为随机崩溃、错误结果或运行时失败；换到 L0 更大的形态时，写死的保守值又浪费容量。

改造是把 L0 容量变成运行时输入：启动前查询目标芯片的 L0A/L0B/L0C 实际容量，按容量、对齐和数据类型计算合法 tiling 上界；若当前 groupTile/baseK 组合超限，按可证明安全的粒度自减（例如对半缩小 K 方向分块或减少驻留份数）并重新校验，直到全部 `InitBuffer` 落在容量内。容量充足时保持原 tiling，不做无谓缩小。

反事实：写死容量时，同一份代码只在容量足够的芯片上通过，容量变小即失败；运行时查询后，失败边界随实际容量移动，且能在容量更大的芯片上保留更大分块。

边界：本条是稳定性与可移植性守卫，不承诺性能提升；自减可能降低单核计算效率，因此必须在「能跑」与「跑得快」之间记录实际选择。查询失败或单位不明时应走保守默认并显式告警，不能静默假定容量。

## 2. 性能问题模式

- 同一 kernel 在部分芯片形态上随机崩溃/报错，缩小 baseK 或减少缓冲份数后恢复。
- 崩溃点集中在 `InitBuffer`、L0 分配或首次 MMAD 前后，且与输入数值无关。
- 容量假设来自模板常量，目标芯片的实际 L0 尺寸更小。
- 在容量更大的芯片上，固定 tiling 明显小于可用容量，单核效率偏低。

## 3. 正确性红线

- L0A、L0B、L0C 分别核算，不能用一个总容量代替三者各自的限制。
- 仓内 [GetCoreMemSize](../../../apis/utils_api/platform_info/platform_ascend_c/get_core_mem_size.md) 返回字节，先核对目标 SDK 版本和平台对象是否适用。按实际布局、对齐、同时存活份数及目标接口额外保留重算各分区预算。
- 自减只改变合法参数组合，不改变数学语义、输出覆盖和尾块处理；自减后的 K 分段必须完整覆盖有效区间。
- 容量不足且无法通过自减满足时，必须显式失败或走已验证的回退路径，不能继续启动。
- 查询不可用或数据无效时，只接受已对目标 SKU 和执行模式验证的保守路径；否则报告无可确认的合法配置。

## 4. 泛化条件

适用范围限于能读取目标 L0 容量并按真实各层存活缓冲选合法 tile 的 Host Tiling。分别校核数据类型、对齐、双缓冲峰值和失败分支。参见[目标容量接口](../../../apis/utils_api/platform_info/platform_ascend_c/get_core_mem_size.md)和[容量约束候选实例](../../../operators/aclnn/transformer/gmm/grouped_matmul_add_950.md)。

适用：

- 同一份 Matmul/CV 融合 kernel 需要在多种 L0 容量形态上运行。
- tiling 中存在由 L0 容量约束的 baseK、baseM/baseN、缓冲份数或驻留策略。
- 目标 SDK 提供可靠的容量查询接口。

不适用 / 需退回：

- 目标平台容量固定且编译期已知，运行时查询没有增量。
- 自减会破坏必须保持的分形对齐或最小粒度，且没有合法的更小组合。
- 查询接口返回不可信值；此时应改用平台文档常量并保留人工核对。

与 [l1_stage_depth_multi_buffer_gate（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/l1_stage_depth_multi_buffer_gate/strategy.md) 的分流：后者在 L1 加深缓冲前做容量与体量门槛；本条在 L0 侧按实际容量反解合法 tiling。与 [onchip_buffer_liveness_reuse（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/onchip_buffer_liveness_reuse/strategy.md) 的分流：后者复用存活期不重叠的缓冲；本条在容量不足时缩小参数而不是复用空间。

## 5. 实施步骤

1. 列出 tiling 中所有由 L0 容量约束的参数与它们的消费者。
2. 接入目标 SDK 的 L0A/L0B/L0C 容量查询，统一单位与类型宽度。
3. 根据超限分区和目标布局列出已支持的合法候选，逐一核对分形、尾块、缓冲及输出归约协议；不固化自减顺序。
4. 保留原固定 tiling 作为容量充足时的快路径。
5. 在容量边界前后各一档、非对齐尾块和多核场景验证。
6. 记录实际选择的 tiling 与容量来源，便于事后归因。

## 6. LLM 前置问题

哪些 tiling 参数受 L0 容量约束？目标芯片的 L0A/L0B/L0C 实际容量是多少、单位是什么？自减顺序是否会破坏分形对齐？容量不足时的回退路径是什么？查询失败如何告警？

## 7. 验收标准

容量边界前后均能启动且结果正确；容量不足时按预期自减或显式失败，不出现随机崩溃；容量充足时不因守卫而缩小分块。自减路径的性能代价单列，不能用「能跑」代替性能验收。

## 检索卡（短卡）

动作：按实际字节预算分别检查 L0A、L0B、L0C，挑选合法 tile。
适用：能读取目标 L0 容量并按真实各层存活缓冲选合法 tile 的 Host Tiling。
限制：使用可核证的目标预算，计入对齐和在途份数；无合法候选时回退或明确失败。
范围：Host tiling 的容量准入。
检索词：l0_capacity_runtime_guard、GetCoreMemSize、L0A、L0B、L0C、容量。
机会：在发射前拦截超限配置，并避免容量变大时始终使用保守块。
代价：查询与筛选占 Host 时间，较小合法 tile 可能降低吞吐。
