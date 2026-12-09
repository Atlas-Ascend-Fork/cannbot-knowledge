---
type: Optimization
title: "原生 fp32 Cube 单 pass 替代 hi/lo 多 pass"
description: "使用目标支持的非 HF32 原生 FP32 运算路径，验证能否替代 hi/lo 多 pass。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.programming_model.execution_unit.vector, topic.tiling, topic.implementation.synchronization]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/native_fp32_cube_single_pass/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：原生 fp32 Cube 单 pass 替代 hi/lo 多 pass

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/native_fp32_cube_single_pass.md#L55)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

**本策略核心动作：** 仅切换等价精度合同允许的原生 fp32 路径并移除不再使用的 hi/lo 数据；保持分核与块形。

本次只评估该主干预的直接作用；布局、容量、尾块、所有权与必需同步的联动是正确性义务，不另计独立收益。独立的其他独立优化不得默认同时启用，也不继承原组合的历史收益。

## 2. 性能问题模式

FP32 输入路径目前通过 hi/lo 分解和多 pass 计算，分解或中间平面开销可测。须证明所选 SDK、指令、操作数格式及开关确实执行目标原生算术。FP32 输出并不能证明输入未在乘法前降精度，见仓内 [HF32 说明](../../../apis/simd_api/basic_api/cube_compute_isasi/mmad_compute_key_features/hf32.md)。

## 3. 正确性红线

保留原输出、精度和确定性合同，不根据单 pass 推断位型等价。核对 L0B 分形、stride、分段 K、Bias、首次累加初始化、尾 M/N/K 和中间转换。精度设置在合法作用域内切换，并验证并发或后续 launch 不继承不该继承的状态。旧路由及其需用的 hi/lo 平面保留给不支持的形状和配置。

## 4. 泛化条件

适用范围限于 Mmad 支持的 float 输入与 float 累加组合。按目标默认配置和 SetHF32Mode 核对实际计算精度，以原算子精度合同对照拆分实现。参见[Mmad 类型范围](../../../apis/simd_api/basic_api/cube_compute_isasi/mmad_compute/mmad.md)和[HF32 精度开关](../../../apis/simd_api/basic_api/cube_compute_isasi/mmad_compute_aux_config/set_hf32_mode.md)。

## 5. 实施步骤

先核实接口实际计算模式，固定输入形状与输出合同，再单独比较原多段累加与单次 FP32 路径。

## 6. LLM 前置问题

所谓 FP32 输入是否发生隐式降精度？长 K 的累加误差由什么用例检验？

## 7. 验收标准

固定块形与分核，编译并核对实际模式和 pass 数。覆盖 M=1、小 N、长 K、相消、极值与合同指定 NaN/Inf，比较精度、转换流量、Cube 时间与端到端。原生特性、数值或性能达不到要求时走原 hi/lo 路径。

## 检索卡（短卡）

动作：切换已证实的原生 FP32 指令路径，去除该分支无用的 hi/lo 处理。
适用： Mmad 支持的 float 输入与 float 累加组合。
限制：FP32 输出不足以排除 HF32；核对实际模式、布局与特别形状。
范围：同任务配置内更换乘加实现。
检索词：native_fp32_cube_single_pass、FP32、HF32、hi/lo、MMAD。
机会：减少实际 pass 数和格式转换。
代价：原生路径吞吐可能下降，仍需保留小形状和精度回退。
