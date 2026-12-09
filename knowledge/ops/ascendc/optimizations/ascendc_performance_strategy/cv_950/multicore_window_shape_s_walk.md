---
type: Optimization
title: "调整核阵列窗口形状以改善操作数局部性"
description: "保持块形与遍历规则，只对照二维并发窗口形状对共享面板复用的影响。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.tiling, topic.implementation.synchronization, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/multicore_window_shape_s_walk/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：调整核阵列窗口形状以改善操作数局部性

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/multicore_window_shape_s_walk.md#L38)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅改变二维核阵列窗口形状；保持既有遍历次序与缓存策略。

本次只评估该主干预的直接作用；布局、容量、尾块、所有权与必需同步的联动是正确性义务，不另计独立收益。独立的其他独立优化不得默认同时启用，也不继承原组合的历史收益。

## 2. 性能问题模式

已有二维映射和多个任务波次，当前并发块访问的面板过于分散。比较并发窗口的行列数，观察实际同波次复用及 L2 至主存流量。核内先后顺序或错峰属于另一项试验。

## 3. 正确性红线

枚举窗口与块坐标，证明完整覆盖、单块只有一个所有者，输出和归约顺序不变。窗口尾部按真实范围映射，空任务不读写无效块；无法沿用合法尾部规则时退回原调度。峰值符合同一目标拓扑和容量。

## 4. 泛化条件

适用范围限于实际 Tiling 支持的 M/N 宏块和蛇形映射。保持每个输出 tile 的归属，按目标地址和活跃核对照不同窗口的复用与负载。参见[A3 宏块实现](../../../operators/aclnn/nn/matmul/fused_quant_matmul_weight_nz.md)和[950 宏块实现](../../../operators/aclnn/nn/matmul/quant_matmul_950.md)。

## 5. 实施步骤

固定原遍历和缓存策略，只扫描合法二维核阵列窗口形状，并检查跨窗口的任务覆盖。

## 6. LLM 前置问题

收益来自窗口形状还是 S 形遍历？怎样固定后者做独立对照？

## 7. 验收标准

固定块形、遍历规则、缓存策略和参与核数，扫描窗口纵横比，记录每波次并发面板地址、L2 命中、主存字节、尾核等待与总耗时。覆盖短窗口和非整除边界。复用没有兑现或尾部开销抵消时恢复原映射。

## 检索卡（短卡）

动作：只改二维并发窗口纵横比，保持原块形和遍历规则。
适用：实际 Tiling 支持的 M/N 宏块和蛇形映射。
限制：映射不重不漏，尾部沿用已验证规则。
范围：并发核同一波次接触的面板集合。
检索词：multicore_window_shape_s_walk、L2、并发窗口、面板复用。
机会：降低同波次不同面板的主存回取。
代价：纵横比改变可能增加尾核闲置或压缩另一侧复用。
