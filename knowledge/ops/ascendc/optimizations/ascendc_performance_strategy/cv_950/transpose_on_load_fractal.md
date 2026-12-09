---
type: Optimization
title: 加载时完成矩阵分形转置以免预转置
description: 逻辑转置的矩阵操作数可在合法搬运路径中直接进入消费布局，减少独立预转置的读写和启动。
tags:
- task.optimization
- topic.data_movement.layout_transform
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/transpose_on_load_fractal/strategy.md
  role: supporting
created_at: '2026-12-01T09:17:00Z'
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：加载时完成矩阵分形转置以免预转置

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/transpose_on_load_fractal.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

矩阵乘的某一操作数在全局内存中是「逻辑转置」的布局时，常见做法是先在 Host 或独立 kernel 里把它转成消费端期望的布局，再让主 kernel 按普通路径加载。这会多出一次完整读写、一个额外 kernel、一块 workspace，并在端到端关键路径上增加一段与主计算串行的搬运。

改造是把转置折叠进加载：按目标分形/NZ 的物理坐标直接计算源地址，用带转置语义的搬运或分形装载，把源数据按消费端需要的排列写入 L1/L0。主 kernel 看到的是已就绪的目标布局，Host 预转置与独立转换 kernel 被删除。收益来自省掉的整段读写、launch 与 workspace，而不是提高单次搬运带宽。

反事实：保留预转置时，端到端包含一次全量读 + 全量写 + 转换 kernel；折叠后这部分消失，主循环的搬运量与计算不变。

边界：只有当源布局与目标布局的差异可以由加载地址映射表达（转置、步长重排、分形内重排）时才成立。若还涉及数据类型转换、量化/反量化或跨块重排，加载侧无法独立完成，仍需独立阶段。分形坐标必须以目标 SDK 的定义逐元素核对，不能把「Z 形」之类描述直接当地址公式。

## 2. 性能问题模式

- 时间线上主 kernel 之前有一段独立的转置/预打包 kernel，耗时与操作数大小成正比。
- Host 侧在每次调用前做一次全量转置，端到端包含一次额外读写。
- 预转置产物占用一块与操作数同量级的 workspace。
- 主 kernel 的搬运效率正常，但端到端被预转置段拉长。

反向判据：操作数很小、预转置成本可忽略，或源布局无法用加载地址映射表达，则收益有限。

## 3. 正确性红线

- 分形/NZ 的行列、块内顺序、stride 单位和对齐必须按目标 SDK 逐元素核对；转置只改变地址映射，不改变逻辑值。
- 尾块、非对齐内轴和边界 tile 的转置映射必须单独验证；不能只验证整块对齐形状。
- 多核分区后，每个核读到的源区间与目标分形必须一一对应，不能跨核读到邻居数据。
- 删除预转置后，原消费方对布局的假设必须全部满足；任何仍按旧布局解释的元数据（stride、offset、scale 布局）同步修正。
- 若加载指令本身不支持所需转置粒度，必须退回独立转换，不能用手写标量循环替代。

## 4. 泛化条件

适用范围限于 L1→L0A/L0B 目标 LoadData 转置重载支持的布局与数据类型。源操作数坐标、旋转方向及目标分形步长均按真实重载核对。参见[LoadData 转置合同](../../../apis/simd_api/basic_api/cube_compute_isasi/cube_compute_load/load_data_with_transpose.md)。

适用：

- 操作数在源侧是转置/步长重排布局，消费端需要另一种固定布局。
- 差异可由加载地址映射或带转置语义的搬运表达。
- 预转置的读写、kernel 与 workspace 成本在端到端中可见。

不适用 / 需退回：

- 同时需要 dtype 转换、量化/反量化或跨块重排。
- 源布局的步长/对齐使加载无法形成合法分形。
- 操作数很小，预转置成本可忽略。

与 [aiv_prepack_unaligned_nd_to_nz（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/aiv_prepack_unaligned_nd_to_nz/strategy.md) 的分流：后者在算子内由向量核做 ND→NZ 预转换；本条把转置折叠进加载地址映射，不再产生独立转换阶段。与 [cross_call_prepack_cache](cross_call_prepack_cache.md) 的分流：后者跨调用复用预打包结果；本条直接消除预打包。与 [layout_transform_hoist_to_producer（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/layout_transform_hoist_to_producer/strategy.md) 的分流：后者把转换上移到生产侧；本条把转换下沉到消费侧加载。

## 5. 实施步骤

1. 写出源布局与目标分形布局的逐元素坐标映射，确认差异只是转置/步长重排。
2. 选择支持该映射的搬运/加载路径，核对 stride、对齐和尾块语义。
3. 删除 Host 预转置与独立转换 kernel，保留开关与回退路径。
4. 修正所有依赖旧布局的 stride、offset、scale 和元数据。
5. 在整块、尾块、非对齐、多核边界上逐字节验证。
6. 比较端到端、主 kernel 时间、额外读写字节与 workspace 峰值。

## 6. LLM 前置问题

源布局与目标布局的差异是否只是转置/步长重排？目标分形的坐标定义在哪里核对？加载路径是否支持所需粒度？删除预转置后哪些元数据仍按旧布局解释？尾块和非对齐如何映射？

## 7. 验收标准

预转置 kernel、额外读写和 workspace 消失；主 kernel 时间不劣化；整块、尾块、非对齐和多核边界逐字节一致。若加载路径无法表达该映射或主 kernel 因布局变慢，回退独立转换并重新归因。

## 检索卡（短卡）

动作：加载时完成矩阵分形转置以免预转置
适用： L1→L0A/L0B 目标 LoadData 转置重载支持的布局与数据类型。
限制：分形/NZ 的行列、块内顺序、stride 单位和对齐必须按目标 SDK 逐元素核对；转置只改变地址映射，不改变逻辑值。
范围：MatMul 操作数搬入片上时的转置及分形布局。
检索词：transpose_on_load_fractal、onchip_layout_transform、layout_transform_overhead、intermediate_traffic、dram_traffic、transfer_bytes、kernel_duration。
机会：时间线上主 kernel 之前有一段独立的转置/预打包 kernel，耗时与操作数大小成正比。
代价：删除预转置后，原消费方对布局的假设必须全部满足；任何仍按旧布局解释的元数据（stride、offset、scale 布局）同步修正。
