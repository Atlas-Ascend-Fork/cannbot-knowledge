---
type: Optimization
title: "MX Matmul 合并 Scale 小搬运"
description: "排查同一矩阵乘中随 K 分块反复发起的 Scale 小搬运，验证扩大预取窗口能否降低 MTE2 等待。"
tags: [task.optimization, topic.data_movement, topic.programming_model.execution_unit.cube, topic.programming_model.execution_unit.vector, topic.tiling, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/scale_panel_k_independent_coalescing/strategy.md
  role: supporting
created_at: '2026-12-01T09:17:00Z'
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：MX Matmul 合并 Scale 小搬运

> 本文为固定源提交 `da8be857` 的机制先验整理，当前为 `draft` 状态，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/scale_panel_k_independent_coalescing.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

主数据按 K 块搬入时，若每个 K 块都单独发起一笔很小的 Scale 搬运，可尝试让一次 Scale 搬入覆盖多个主 K 块。保持每个量化组的系数与原消费坐标一一对应。预取倍率、布局和 L1 预算见 [MX Matmul Scale 驻留与预取权衡](../../../guides/matmul/mx_matmul_scale_residency_and_preload_tradeoffs.md)。

## 2. 性能问题模式

对照源码和流水线，定位同一侧的 Scale 搬入。若小请求数量随主 K 块数增长，且对应的 MTE2 等待暴露在计算关键路径，再评估合并搬运。记录单笔字节、请求数、实际流量与等待时间。已有合并窗口或瓶颈在计算端时，优先沿采集到的瓶颈继续排查。

## 3. 正确性红线

- 分别核对 [ScaleA](../../../apis/simd_api/adv_api/cube_compute/matmul_kernel/set_tensor_scale_a.md) 和 [ScaleB](../../../apis/simd_api/adv_api/cube_compute/matmul_kernel/set_tensor_scale_b.md) 的布局、转置、步长和量化组映射。合并窗口内每个主 K 块仍从原对应的 Scale 位置取值。
- 使用目标搬运支持的地址和描述符。最后一个窗口按实际有效 K 和量化组覆盖计算，处理对齐填充和空尾。每个窗口在最后一次读取完成后才能覆写。
- 把 A/B、ScaleA/ScaleB、双缓冲及其他同时驻留区计入同一份 L1 峰值预算。Bias 按原路径取值和交付。

## 4. 泛化条件

适用于 950 上 Scale 能独立预取的 MX Matmul 路径。主 K 分块保持不变，以 Scale 搬运窗口作单变量对照。若实现必须改主块形才能腾出 L1，按[辅助操作数事务与主分块](auxiliary_operand_transaction_aware_tiling.md)另做对照。复用同一判断方法到其他量化格式前，先核对该格式的布局、分组和搬运合同。

## 5. 实施步骤

1. 从目标 kernel 的源码和剖析记录确认热点确是 Scale 小搬运，区分 ScaleA、ScaleB 及主数据搬运。
2. 固定输入、主块形、分核、数值合同和计算顺序。选择目标可表达的较大 Scale 窗口，列出每个 K 块对应的 Scale 偏移、最后消费者和尾组处理。
3. 先对照输出，再比较搬运请求、实际搬运字节、MTE2 等待和 kernel 耗时。若预取降低了计算并发、挤占主缓冲或收益落在测量噪声内，恢复原窗口。

## 6. LLM 前置问题

小请求真的是 Scale 吗？热点落在哪一侧？当前一条请求覆盖几个 K 块？尾组、最后消费者和 L1 峰值有没有证据？

## 7. 验收标准

覆盖整组、尾组、不整除 K 和连续多轮窗口复用。按原算子精度合同对照结果，核对每个 K 块的 Scale 坐标与槽归还。验收时同时记录实际流量与端到端耗时，区分请求数下降和真实收益。本卡是来源机制的排查草案，收益须在目标算子实测。

## 检索卡（短卡）

动作：扩大独立 Scale 预取窗口，让一次搬入覆盖多块主数据。
适用：950 MX Matmul 的 Scale 小请求造成可见的 MTE2 等待。
限制：维持原分组映射、尾组、槽生命周期和 L1 峰值预算。
范围：同一矩阵乘的 Scale 搬运窗口。
检索词：scale_panel_k_independent_coalescing、MX Matmul、Scale 小搬运、K 面板、MTE2 等待。
机会：量化 MatMul 中 scale 面板按 K 分块重复小搬运导致 MTE2 事务利用率低。
代价：额外 Scale 驻留可能压缩主数据缓冲或并发。
