---
type: Optimization
title: "把逐 lane 的全局访存换成批量搬运落片后再按片访问"
description: "逐 lane 直接读全局内存，每次访问都要等访存仲裁返回；全局访问与片上访问的单指令耗时差一个数量级，访存时延直接暴露在流水里。改造是用搬运单元把数据批量搬到片上（连续大块、事务友好），lane 改从片上读；输入小于片上容量时整块一次搬入，此后全部访问都命中片上。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.tiling, topic.implementation.synchronization, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/lane_access_onchip_staging/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：把逐 lane 的全局访存换成批量搬运落片后再按片访问

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/lane_access_onchip_staging.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

逐 lane 直接读全局内存，每次访问都要等访存仲裁返回；全局访问与片上访问的单指令耗时差一个数量级，访存时延直接暴露在流水里。改造是用搬运单元把数据批量搬到片上（连续大块、事务友好），lane 改从片上读；输入小于片上容量时整块一次搬入，此后全部访问都命中片上。

反事实：不做暂存时，逐 lane 访存每次付全局时延，等仲裁的占比随访存密度上升。

边界：源库反例显示，计算与发射已接近上限或输入远大于输出且复用度低时，前置搬入可能无净收益或导致劣化；在目标设备按实际搬入量和复用度重测；片上装不下时须分块预取，否则失去意义；片上访问若按宽地址计算会引入多余指令，须改用窄位宽指针形式。

## 2. 性能问题模式

- 访存等待类指标（等仲裁占比）高，单条全局读的平均耗时远高于同规模片上读。
- 全局读与片上读的指令数相等却仍慢数倍。
- 发射占比同样高（提示计算已近上限，需先判瓶颈再决定是否投入）。
- 大比例缩小且低复用的用例上，改造后反而变慢。

## 3. 正确性红线

- 搬入长度与掩码必须覆盖尾块，否则读到未定义数据。
- 片上缓冲容量校验（含双缓冲）必须硬性通过，超出即回退通用模板。
- 片上缓冲被同核多条流水生产/消费时，搬入→计算→写回的事件链不可省（UB 为每核私有，跨核交接须走 GM + CrossCoreSetFlag/WaitFlag 或 SyncAll）。
- 地址宽度与指针形式变更后须复查是否引入宽地址运算。

## 4. 泛化条件

适用范围以 Take 的 GM 直接访问与整体搬入 UB 的双路径为例。仅对形状、临时空间和 offset 位宽满足条件的分支切换。参见[片上 staging 路径](../../../operators/aclnn/nn/index/take_950.md)。

适用：任何"逐元素执行加元素级散读"的核函数，且计算侧尚有余量。

matmul 家族的迁移路径：混合专家的分派与权重聚集阶段的逐 token 读（token 隐状态、缩放表、索引表批量落片后再算）、量化矩阵乘的逐元素量化参数读取。

不适用：输入远大于输出且复用度低（净亏）；计算与发射已饱和（收益不可兑现）；数据量小到批量搬运的启动开销高于收益。

分流：与 [operand_full_load_l1_residency（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/operand_full_load_l1_residency/strategy.md)（单侧操作数全载常驻）互补——本条是访存路径替换，全载只是其容量分支；与 [small_shape_fully_resident_template（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/small_shape_fully_resident_template/strategy.md)、[aiv_prepack_unaligned_nd_to_nz（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/aiv_prepack_unaligned_nd_to_nz/strategy.md) 相邻；判瓶颈用 [pipe_cycle_budget_and_bound_gating（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/pipe_cycle_budget_and_bound_gating/strategy.md)。

逆向准入与补充边界（弱证据）：离散小包场景（访问粒度很小、地址分散）下逐 lane 直访可能反而更优——批量搬运的带宽优势成立但有边界，须按访问包大小与散度分档判断，不能一律改用落片；索引数据本身已在片上、或瓶颈在计算与搬运而不在标量侧时延的场景，本条不适用。与 [index_staging_and_gather_direction](index_staging_and_gather_direction.md)、[source_side_bulk_load_onchip_reorder（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/source_side_bulk_load_onchip_reorder/strategy.md) 两个同族方向按散度与粒度分流互指。

## 5. 实施步骤

1. 取访存等待占比与单指令访问耗时，确认时延是暴露项；同时核对计算与发射占比，判断收益上界。
2. 估算搬入量与收益（复用次数、缩小比），先做小样本对照排除低复用与大缩小比反例。
3. 选块形使搬入请求连续、事务填充率高，尾块显式掩蔽。
4. lane 侧改为片上读，片上地址生成尽量用窄位宽与指针形式。
5. 容量允许则整块一次搬入并常驻；否则分块加预取（可双缓冲）。
6. 全量回归：含小形状、大缩小比、不可全载三类边界。

## 6. LLM 前置问题

访存等待占比与单指令访问时延量级各是多少？总数据量与片上容量之比？输入输出尺寸比与复用次数？计算与发射是否已近上限？是否支持片上预取与双缓冲？

## 7. 验收标准

目标场景端到端提升；低复用与大缩小比用例不劣化（回退门限明确）；片上访问指令数不因地址位宽膨胀；结果一致。

## 检索卡（短卡）

动作：把逐 lane 的全局访存换成批量搬运落片后再按片访问。
适用：任何"逐元素执行加元素级散读"的核函数，且计算侧尚有余量。
限制：搬入长度与掩码必须覆盖尾块，否则读到未定义数据。
范围：向量 lane 访存前的 GM 批量搬入与片上地址映射。
检索词：lane_access_onchip_staging、transfer_consolidation、latency_exposure、dependency_stall_time、latency_distribution、pipe_busy_share、performance_step_change。
机会：访存等待类指标（等仲裁占比）高，单条全局读的平均耗时远高于同规模片上读。
代价：片上缓冲容量校验（含双缓冲）必须硬性通过，超出即回退通用模板。
