---
type: Optimization
title: "前级 Matmul 尾部预载后级独立操作数"
description: "在前级 Matmul 尾部预载后级已就绪的独立面板，以原供数和后级首算等待判断净收益。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/chained_matmul_next_stage_operand_preload/strategy.md
  role: supporting
created_at: "2026-12-02T06:33:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：前级 Matmul 尾部预载后级独立操作数

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/chained_matmul_next_stage_operand_preload.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

后级通常有一侧操作数依赖前级结果，另一侧来自已就绪的输入。依赖侧尚未生成时，独立侧仍可提前搬运。为其提供与前级仍在读取的槽不重叠的空间，在前级最后计算期间下发预加载，使后级开始时供数更早完成。

这不是 [prefetch_depth_adaptive（A3）](../cv_a3/prefetch_depth_adaptive.md) / [prefetch_depth_adaptive（950）](prefetch_depth_adaptive.md) 的同一 Matmul K 队列加深，也不是 [同阶段下一 M/N 面板预加载](matmul_mn_mte2_early_preload.md)；与 [singlecore_k_panel_nbuffer_schedule（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/singlecore_k_panel_nbuffer_schedule/strategy.md) 的单级 K 面板供数区别在于跨两级 Matmul 的操作数生命周期与阶段切换。

## 2. 性能问题模式

前级尾部存在可利用搬运窗口，后级独立输入地址已知且数据就绪，但加载直到阶段切换后才启动。记录该操作数搬运下发与完成时刻、后级首条 MMAD 等待、前级最后读槽时刻、搬运字节量及峰值一级缓存占用。仅增加槽数而未提前供数不能证明机制成立。

## 3. 正确性红线

- 预加载对象必须不依赖尚未生成的前级输出，且输入写入已经完成并具有正确可见性。
- 预加载不得覆盖前级最后 K 面板仍在读取的空间；独立第三槽只是一种实现，实际槽数由生命周期推导。
- 前后级常驻操作数复用同一片上区域时，别名切换必须等待前级最后读取完成，再允许后级写入；预加载完成与后级首次读取之间保留同步。
- 峰值一级缓存预算包含两阶段交叠存活的全部操作数、对齐填充与安全余量；转置、stride 和尾块参数由各自阶段独立计算。
- 预热、短循环、最后块和跨任务复用不越界、不漏等、不额外加载无效面板。

## 4. 泛化条件

适用范围限于各级均可用 AIC 完成、后级独立操作数已就绪的 GM→L1 路径。只预载到不与在用数据别名的空闲槽，保持旧末读与新搬入完成边。参见[ND→NZ 搬入](../../../apis/simd_api/basic_api/cube_compute_isasi/cube_compute_load/data_copy_gm_to_l1_nd2_nz.md)和[流水完成边](../../../apis/simd_api/basic_api/sync_control/intra_core_sync/set_flag_wait_flag_isasi.md)。

适用：后级独立输入提前就绪、前级尾部可掩盖搬运、片上容量允许交叠。拒绝：输入依赖前级结果；空闲槽不足；搬运已饱和且预加载延误前级关键供数；后级首条 MMAD 的等待主要来自向量处理或其他依赖；短循环没有可用窗口。

## 5. 实施步骤

1. 标记两阶段依赖、槽位所有权和末次读写，确认可提前的最小操作数面板。
2. 在容量预算内分配独立空间，保持 tile、计算顺序和数据类型不变。
3. 将加载移至前级尾部，显式完成预加载就绪及别名区域切换同步。
4. 对照后级首条 MMAD 的输入等待、预加载提前量、原级供数和峰值容量，验证全部首尾路径。

## 6. LLM 前置问题

后级哪一侧输入真正独立？前级最后一次读槽何时完成？常驻操作数是否别名？一级缓存 交叠峰值多少？首 MMAD 究竟等待哪条依赖？

## 7. 验收标准

精度、尾部、短循环与多任务槽复用全部正确；后级独立输入更早就绪且首 MMAD 供数等待减少，目标完整 kernel 时间改善。若输入等待未减少，跨级提前供数归因不成立；若延误前级或容量开销抵消收益，回退原阶段调度。

试验应保持启动范围、tile、数据类型和计算路径一致。若前级供数等待增加抵消后级收益，或槽位可见性无法证明，恢复原加载时点和槽配置。

## 检索卡（短卡）

动作：在前级尾部把后级已就绪的独立输入预载到合法空闲槽。
适用：各级均可用 AIC 完成、后级独立操作数已就绪的 GM→L1 路径。
限制：最后读者完成才释放槽；后级读前必须确认预取完成；按真实对齐后的交叠存活算容量。
范围：阶段间独立面板的加载时点。
检索词：chained_matmul_next_stage_operand_preload、末次读取、handoff_wait_time、onchip_footprint。
机会：后级第一条 MMAD 等待独立输入且搬运流水有空档。
代价：增加交叠容量和搬运争用，可能拖慢前级供数。
