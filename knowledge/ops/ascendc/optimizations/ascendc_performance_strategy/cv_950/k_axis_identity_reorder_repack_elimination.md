---
type: Optimization
title: "卷积转 GEMM 时联合映射 K 轴以省去权重 repack"
description: "对输入和权重采用同一 K 轴枚举；原生权重可按目标 GEMM 格式直接读取时省去 repack。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.programming_model.execution_unit.vector, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/k_axis_identity_reorder_repack_elimination/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：卷积转 GEMM 时联合映射 K 轴以省去权重 repack

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/k_axis_identity_reorder_repack_elimination.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

卷积/分组矩阵乘转成 GEMM 时，常把归约轴按 `(kk, ci)` 排列（`k = kk·Ci + ci`），再执行一次权重 repack，把原生 `W[co][ci][kk]` 转成 Cube 期望的 `wk[co][k]`。这次 repack 需要独立 kernel、workspace 和缓存，且每次权重变化都要重做。

改造是改变 K 轴的枚举顺序为 `(ci, kk)`（`k = ci·K_dim + kk`）。在这种顺序下，经典 repack 布局 `wk[co][ci·K_dim + kk]` 与原生 `W[co][ci][kk]` 逐字节相同，Cube 可以直接把原生 W 当作 A/B 操作数读取，repack kernel、workspace 与缓存整段消失。数学语义不变：归约仍覆盖全部 `(ci, kk)` 组合，只是枚举顺序换了。

反事实：保留原 K 序时，每次权重变化都要 repack 一次，端到端包含一次全量读 + 全量写与一个额外 kernel；重排后这部分消失，GEMM 的归约项与计算量不变。

边界：恒等成立的前提是「原生布局」与「目标 repack 布局」只差 K 轴的枚举顺序，且两者的 stride/对齐/分形内顺序完全一致。若 Cube 期望的物理格式还包含分形内重排、类型转换或跨块交错，单纯换 K 序不能消除转换，仍需独立阶段。坐标必须按目标 SDK 的 layout 定义逐元素推导，不能把示意公式当通用地址映射。

## 2. 性能问题模式

- 主 GEMM 之前有一段权重 repack kernel，耗时与权重大小成正比。
- 每次权重更新都重做 repack，跨调用缓存难以命中。
- repack 产物占用一块与权重同量级的 workspace。
- 主 GEMM 本身效率正常，端到端被 repack 段拉长。

反向判据：权重很小、repack 成本可忽略，或目标格式还要求额外重排/转换，则收益有限。

## 3. 正确性红线

- 在每个组内对输入和权重使用同一 K 双射；每个 `(ci, kk)` 各出现一次且配对不变。卷积坐标逻辑恒等不保证浮点累加位型恒等，变化须满足原精度与确定性合同。
- 原生 W 的 stride、offset、对齐与目标 GEMM 的读取格式逐字段一致；只换枚举顺序，不改变元素值。
- 卷积的 padding、dilation、stride 在 K 轴重排后仍按原语义映射到 `(ci, kk)`；边界像素的零填充位置不能错位。
- 尾块（K 非对齐、Ci 非对齐）必须单独验证；不能只验证整块形状。
- 权重更新、缓存失效和跨调用复用的键必须覆盖布局版本；布局变化不能误用旧缓存。
- 同步映射实际按 K 或 K 组解释的量化元数据；输出通道 Bias 不随 K 重排。目标 tile 不能表示重排后的量化组时保留 repack。

## 4. 泛化条件

适用：

- 卷积/分组矩阵乘转 GEMM，且 repack 只是 K 轴枚举顺序的置换。
- 原生权重布局与目标读取格式在 stride/对齐/分形内顺序上一致。
- repack 的 kernel、workspace 或缓存成本可见。

不适用 / 需退回：

- 目标格式还要求分形内重排、类型转换或跨块交错。
- 原生权重的 stride/对齐与目标格式不一致，换序不足以恒等。
- 权重很小或 repack 已被摊销到可忽略。

与 [layout_transform_hoist_to_producer（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/layout_transform_hoist_to_producer/strategy.md) 的分流：后者把转换上移到生产侧；本条通过选择 K 序让转换在数学上消失。与 [reorder_offload_out_of_bulk_path（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/reorder_offload_out_of_bulk_path/strategy.md) 的分流：后者把重排挪到片上引擎；本条消除重排本身。与 [cross_call_prepack_cache](cross_call_prepack_cache.md) 的分流：后者缓存 repack 产物；本条不再需要 repack。

## 5. 实施步骤

1. 写出原生 W 与目标 repack 布局的逐元素坐标，确认差异只是 K 轴枚举顺序。
2. 推导新 K 序下的卷积索引映射（含 padding/dilation/stride 与尾块）。
3. 修改 GEMM 的 K 轴遍历与权重读取，删除 repack kernel/workspace/cache。
4. 验证每个动态元数据的轴合同，只重编号与 K 绑定的字段。
5. 对照逻辑源坐标和实际读取字节；数值按原精度合同验收，覆盖整块、非对齐 Ci/K、分组、边界像素和相消样本。
6. 比较端到端、repack 段耗时、主 GEMM 时间和 workspace 峰值。

## 6. LLM 前置问题

原生布局与目标 repack 布局是否只差 K 轴枚举顺序？stride/对齐/分形内顺序是否一致？卷积索引在重排后如何映射？哪些元数据仍按旧 K 序解释？尾块和非对齐如何覆盖？

## 7. 验收标准

- 读址与布局：对照显式 repack 基线，逐元素核对原生权重的实际读取位置和值，验证输入与权重的 K 坐标配对和量化元数据映射。覆盖整块、尾块、非对齐、分组及卷积边界。
- 输出正确性：按原算子的精度和确定性合同比较输出。合同要求逐位一致时执行逐位比较，允许数值误差时按原容差验证，并覆盖累加次序敏感的相消样本。结果不满足合同时回退。
- 性能：确认去掉独立的 repack kernel、相应 workspace 与缓存，主 GEMM 时间不劣化，并对照端到端耗时。若目标物理格式仍要求额外转换，保留原 repack 路径。

## 检索卡（短卡）

动作：对输入和权重采用同一 K 轴枚举，满足物理布局要求时让 GEMM 直接读取原生权重。
适用：卷积或分组 GEMM 的权重 repack 只用于改变 K 轴枚举顺序。
限制：逐组核对 K 坐标双射、分形布局、K 轴量化元数据、尾块及正文数值合同；仍需格式转换时保留 repack。
范围：卷积转 GEMM 的 K 坐标映射与原生权重读址。
检索词：卷积转 GEMM、分组矩阵乘、K 轴映射、原生权重布局、权重 repack。
机会：权重更新频繁，重打包时间和临时空间占用可见。
代价：输入读址可能更复杂；重排后的累加次序须通过原算子精度与确定性验收。
