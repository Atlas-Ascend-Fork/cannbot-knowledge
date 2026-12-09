---
type: Optimization
title: "归约合并成标准形后再路由，特化模板准入显式化并保留失败穿透"
description: "按可证明等价的标准形判定特化模板，未命中时使用原参数执行基线派发。"
tags: [task.optimization, topic.implementation.pipeline, topic.tiling, topic.precision, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/canonical_shape_route_gate/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：归约合并成标准形后再路由，特化模板准入显式化并保留失败穿透

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/canonical_shape_route_gate.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

现状是算子按原始形状与轴序直接挑模板：语义等价的形状（含一维轴、轴序等价改写）却命不中特化模板，被通用模板接住。代价有两层：特化收益丢失；主机侧按最坏情况走全量展开链路，下发体量与解析耗时按最大算。

改造分三段：先把形状归约合并成标准形（去掉长度为一的轴、合并相邻且保序的轴），再在标准形上逐级判定准入（维度数、轴序形态、对齐性、单轴尺寸上限），每级写成独立谓词；命中则填最小分块参数并立即返回，未命中返回失败并穿透到下一级，链路末端落到与基线一致的实现。特化未命中时应交给基线路径。即使回退目标相同，也须验证路由开销、实际下发参数及输出均满足原合同。

反事实：不做规范化时，同一逻辑形状会因入参表达方式不同而走不同模板，性能随机抖动；不做失败穿透（准入失败即报错或吞掉）则等价形状被挡在次优路径外。

边界：仅对保持所有输入输出地址映射的表达做规范化。复用同一内核的调用方仍各自检查参数布局与语义；拒绝特化时传回未经修改的原始参数。

## 2. 性能问题模式

- 同一逻辑形状的不同表达耗时相差数倍。
- 主机侧分块耗时在小形状下占比升高；特化模板实际命中率低于其可适用范围。
- 路由分布上出现"该走特化却走通用"的空白带。
- 等价形状族（增删一维轴、轴序等价改写）耗时不一致。
- 诊断三查（二进制层，来源实例）：① 切分参数在动静态两版间不一致；② 由形状设置产生的长度为一的轴未在编译层化简（可用 pass 原语消除）；③ 计算段残留非线性表达式——把其求值后移、恢复步长优化即消。

## 3. 正确性红线

- 合并相邻轴前，对所有操作数验证连续 stride、广播与量化分组边界，保留归约顺序并防止轴长乘积溢出；只有坐标映射为恒等且输出仍需要独立物化时，才考虑纯搬运。须核对别名和目标布局合同。
- 复用内核的调用方只有在输入合同、tiling key 与参数 ABI 都一致时才可使用精简分支，否则走原兼容路径。
- 穿透链末端必须落到与基线一致的实现。
- 等价形状族回归须确认原有受支持形状均可用，未命中的输入走等价基线路径。

## 4. 泛化条件

适用范围以 Transpose 的标准形归约和特化守卫为例。只删除长度为一且语义等价的轴、合并相邻保序轴。各特化失败必须落到等价通用路径。参见[标准形路由实现](../../../operators/direct/math/conversion/transpose_950.md)。

适用：任何"多模板加形状路由"的矩阵家族算子（批维折叠判定、分组维归约、量化轴并入）。迁移路径是先把形状表达规范化，再按规范化后的形状选实现。

不适用：单模板算子；形状在编译期已完全常量化的场景。

边界：与 [broadcast_batch_fold_into_m（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/broadcast_batch_fold_into_m/strategy.md) 的分流——那条是单点形状变换（批维折进输出维），本条是全局路由协议（规范化加准入加穿透）。与 [adaptive_tiling_params（A3）](../cv_a3/adaptive_tiling_params.md) / [adaptive_tiling_params（950）](adaptive_tiling_params.md) 的分流——那条按形状与元素宽度选参数，不涉及形状规范化与失败穿透。与 [split_penetration_exclusive_routing（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/split_penetration_exclusive_routing/strategy.md) 的分流——那条管多路由互斥与穿透深度测试，与本条互补：那条防穿透过度，本条保证穿透有终点。与 [shape_gated_instruction_path_dispatch（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/shape_gated_instruction_path_dispatch/strategy.md) 的分流——本条先规范化形状再准入，那条在给定形状上按特征选实现。与 [contiguous_inner_axis_bulk_path（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/contiguous_inner_axis_bulk_path/strategy.md) 的分流——那条的判定依赖本条产出的标准形轴序。

## 5. 实施步骤

1. 在主机侧分块入口统一插入"去一维轴加合并相邻保序轴"，产出标准形形状与轴序。
2. 在标准形上按维度数、轴序形态、对齐性、单轴尺寸上限逐级判准入，每级写成独立谓词函数。
3. 命中即直填最小分块参数并返回。
4. 未命中返回失败，交下一级路由，末端回落基线分支。
5. 为复用内核的兄弟算子保留跳过标志走全量兼容路径。
6. 用等价形状族回归，确认原有受支持形状均可用，未命中的输入走等价基线路径。
7. 排查期先做上述三查（动静态切分参数一致性、长度为一的轴可否化简、计算段非线性表达式），能归约的形状在入路由前先消掉。

## 6. LLM 前置问题

路由在主机侧还是内核内？是否存在等价形状未命中特化的已知用例？入口是否已有归约工具（去一维轴、合并轴）可复用？兄弟算子是否复用同一内核编译单元？

## 7. 验收标准

对等价形状族比较结果、命中路径和总耗时。未命中用例应覆盖原基线支持范围并满足原精度合同。记录特化命中率与回退开销，性能按目标场景的噪声和回归阈值验收。

## 检索卡（短卡）

动作：消去可安全省略的一维轴并合并合法相邻轴，以标准形测试特化准入。
适用：同一算子存在多个模板，等价形状因表达不同漏命中特化。
限制：证明各操作数地址映射和参数 ABI，失败时用原输入及原参数执行基线。
范围：主机侧形状规范化与模板派发。
检索词：canonical_shape_route_gate、等价形状、tiling key、兼容回退。
机会：比较等价 shape 的命中路径、主机分块时间和总耗时，验证缺口。
代价：多出规范化与谓词成本，同时维护特化入口和原回退。
