---
type: Optimization
title: "同前向多 kernel launch 合并"
description: "合并高频小算子的 Host 侧连续下发与启动路径，降低单次调用的固定调度与同步开销。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.tiling, topic.implementation.synchronization, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/host_launch_merge/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：同前向多 kernel launch 合并

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/host_launch_merge.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

一次前向里拆成多个 kernel 的分段（切 K 的归约段、布局转换段、epilogue 段、初始化段），每段都要付一次 launch 与同步的固定成本：Host 下发、设备调度、段间等待、可能的 H2D 参数拷贝。小 shape 或段数多时，这些固定成本之和可以超过段内真实工作。

改造是在保持段间依赖的前提下减少 launch 次数：把无真实全局同步依赖的相邻段合并进同一个 kernel，用段内同步或阶段屏障替代 kernel 边界；把只依赖 shape 的 tiling、workspace 与参数在多次调用间缓存，避免每次 launch 重新准备；对必须保留的段，减少段间 H2D 与主机等待。

反事实：不合并时，端到端时间随段数近似线性增加一段固定成本；合并后段数下降，固定成本按减少的 launch 数下降，设备计算不变。

边界：合并的前提是段间依赖可表达为段内同步，且同 launch 内的 GM 写后读、workspace 别名和跨核可见性有明确协议。存在必须跨 launch 才能保证的可见性或复位语义时，不能合并。

## 2. 性能问题模式

- 端到端时间与 kernel 数近似线性相关，单段 kernel 时间很短而段间空隙明显。
- 时间线上出现多次 launch、多次 H2D 参数拷贝或多次 stream 等待。
- 每个分段都重复做同一套 tiling/workspace 准备。
- 小 shape 上 kernel 时间总和远小于端到端时间。

反向判据：段数很少、单段计算很长，或段间存在不可替代的全局可见性要求，则收益有限。

## 3. 正确性红线

- 合并后原段间依赖必须由段内同步、阶段屏障或明确的事件协议承接；不能假定同 launch 内 GM 写后读天然可见。
- workspace 与输出缓冲的别名关系在合并后重新核对；相邻段复用同一区域时必须证明前段最后消费者已结束。
- 跨核归约、原子累加和状态标志的初始化/复位责任不能因合并丢失。
- 动态 shape 或运行时分支导致段数变化时，合并路径必须覆盖所有分支，不能只验证固定段数。
- 保留原分段路径作为回退；合并后的输出与分段逐字节一致。

## 4. 泛化条件

适用范围限于目标已有合法同 Kernel 多阶段协议的情况。A3 的 W→H 与 950 的初始化→后续累加，各自保留原中间区可见性与阶段顺序。参见[A3 MIX 多阶段实现](../../../operators/aclnn/cv/image/upsample_bilinear_2d_aa_backward.md)和[950 MIX 多阶段实现](../../../operators/aclnn/transformer/gmm/grouped_matmul_finalize_routing_950.md)。

适用：

- 一次前向包含多个短 kernel，固定 launch 成本占比显著。
- 段间依赖可用段内同步表达，且同 launch 可见性协议已被目标平台验证。
- tiling/workspace 可跨调用缓存，形状集合相对稳定。

不适用 / 需退回：

- 段间依赖只能靠 kernel 边界保证（例如需要完整复位或跨 launch 可见性）。
- 单段计算已很长，launch 成本可忽略。
- 段数随输入动态变化且无法在编译期或 tiling 期确定。

与 [graph_init_kernel_elimination（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/graph_init_kernel_elimination/strategy.md) 的分流：后者消除或下沉初始化 kernel；本条合并的是计算/转换/epilogue 分段。与 [启动参数按值直传](launch_arg_by_value_tiling_fetch_elimination.md) 的分流：后者消除设备侧 tiling 参数的 GM 读取及关联的每调用 H2D 传输；本条改一次前向的 kernel 编排。

## 5. 实施步骤

1. 列出一次前向的全部 kernel、段间依赖、每段耗时与固定成本。
2. 标记可合并的相邻段，写出合并后依赖的承接方式（段内同步/屏障/事件）。
3. 核对 workspace 别名、输出覆盖和状态复位责任。
4. 实现合并路径，保留原分段路径与开关。
5. 比较段数、端到端、kernel 时间和段间空隙；覆盖动态分支。
6. 逐字节验证输出与依赖顺序。

## 6. LLM 前置问题

一次前向有几个 kernel，各自耗时与固定成本多少？哪些段间依赖可以改为段内同步？同 launch 内 GM 写后读是否已有可见性证据？workspace 是否被相邻段复用？动态分支下段数是否变化？

## 7. 验收标准

launch 数与段间固定成本下降，端到端改善而设备计算时间不劣化；所有原依赖在合并后仍成立；动态分支、尾块和 workspace 别名场景通过；保留可回退的分段路径。

## 检索卡（短卡）

动作：同前向多 kernel launch 合并。
适用：目标已有合法同 Kernel 多阶段协议的情况。
限制：合并后原段间依赖必须由段内同步、阶段屏障或明确的事件协议承接；不能假定同 launch 内 GM 写后读天然可见。
范围：同一前向调用的 kernel 启动边界与阶段依赖。
检索词：host_launch_merge、operation_fusion、fixed_per_operation_cost、latency_exposure、kernel_duration、fixed_cost_share、end_to_end_time。
机会：端到端时间与 kernel 数近似线性相关，单段 kernel 时间很短而段间空隙明显。
代价：保留原分段路径作为回退；合并后的输出与分段逐字节一致。
