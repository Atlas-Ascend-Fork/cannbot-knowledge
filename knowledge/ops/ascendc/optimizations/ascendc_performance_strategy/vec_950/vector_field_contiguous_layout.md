---
type: Optimization
title: "字段连续布局替代交错布局以改善向量访问"
description: "仅改变字段物理排列并同步更新生产消费地址；保持运算与并发档位。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/vector_field_contiguous_layout/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：字段连续布局替代交错布局以改善向量访问

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/vector_instruction_fill_and_fold.md#L14)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅改变字段物理排列并同步更新生产消费地址；保持运算与并发档位。

## 2. 性能问题模式

本策略对应的候选瓶颈模式：strided_access_inefficiency, vector_lane_underutilization。这些是来源覆盖的候选症状，不证明当前原因成立。先用当前采集产物定位对应的源码位置；若症状来自其他独立原因，按实际原因选择策略。

## 3. 正确性红线

- 掩码/迭代次数放大到硬件上限后，尾块必须回到保守值，主路径与尾路径分离；把尾块也按满掩码处理会越界写。
- 合轴要求参与合并的两维确实连续且步长一致；非连续合轴会读到错误数据。
- 折叠指令（乘加）与显式两条指令的舍入路径可能不同，精度对舍入敏感的用例要逐项比对。
- 手动展开不得改变累加顺序语义；对可复现性有要求的用例须固定顺序。
- 布局从交错改为按字段连续时，所有生产/消费该数据的地址与步长必须同步修改，漏改会静默错位。

## 4. 泛化条件

- 多轮向量访问同一字段，交错布局使其以非连续步距读取，且能同时修改该缓冲区的生产者和消费者。
- 布局由 ABI、外部观察者或共享写者固定，或重排往返的成本超过向量访存收益时，保留原布局。

以 [950 NMS 按字段布局与消费实现](../../../operators/direct/cv/image/nms_950.md)为例，生产和消费使用同一字段地址映射，并保留外部布局合同。

## 5. 实施步骤

1. 绑定当前基线、采集和源码位置，确认实际原因与本策略核心动作对应。
2. 将本策略核心动作映射到目标代码/API：仅改变字段物理排列并同步更新生产消费地址；保持运算与并发档位。
3. 仅实现本条和保证正确性必需的联动，固定其他独立开关；保留原路径用于对照和回退。
4. 在边界 case 上验证覆盖、精度与生命周期，再采集直接观测量：effective_bandwidth, vector_lane_utilization, kernel_duration；这些观测量需结合具体改法选择，不能只报总时。
5. 使用同一正式口径比较目标耗时与噪声，逐项记录实现偏差、未知项和回退；组合试验另立记录。

## 6. LLM 前置问题

谁创建并读取交错字段？重布局后每个逻辑坐标的物理地址怎样对应？尾块与额外驻留字节如何验收？

## 7. 验收标准

固定输入、设备与工具链，只切换本卡动作做基线对照；直接观测 `effective_bandwidth, vector_lane_utilization, kernel_duration`（对应瓶颈 `strided_access_inefficiency, vector_lane_underutilization`）及端到端耗时，并验证尾块、边界 shape 与数值精度无回归。

该策略来自机制文档先验，来源于源库实际算子优化案例整理，迁移到新算子时须按正文边界复核；若直接指标未改善或任一正确性/精度项不通过，应回退基线。源库硬件分类不等于本卡已验证的平台。

## 检索卡（短卡）

动作：仅改变字段物理排列并同步更新生产消费地址；保持运算与并发档位。
适用：适用范围以 950 NMS 的内部 box 按字段连续布局为例。
限制：同步更新所有生产和消费地址，保持逻辑索引、字段步距和尾块覆盖。
范围：交错字段在片上或工作区的布局及向量访问步距。
检索词：vector_field_contiguous_layout、onchip_layout_transform、strided_access_inefficiency、vector_lane_underutilization、effective_bandwidth、vector_lane_utilization、kernel_duration。
机会：采集定位到 strided_access_inefficiency、vector_lane_underutilization 位于关键路径，且可通过 effective_bandwidth、vector_lane_utilization、kernel_duration 直接验证改善。
代价：布局从交错改为按字段连续时，计入重排搬运和新增驻留，外部 ABI 固定时保留原布局。
