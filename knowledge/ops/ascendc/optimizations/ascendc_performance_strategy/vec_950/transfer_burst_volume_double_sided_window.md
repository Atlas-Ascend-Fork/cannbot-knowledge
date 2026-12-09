---
type: Optimization
title: "单次搬运体量的双向窗口——条数开销与排队时延两侧夹逼"
description: "将单次搬运体量控制在发射条数开销与排队时延的双向窗口内，兼顾突发效率与核间均衡。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.tiling, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/transfer_burst_volume_double_sided_window/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：单次搬运体量的双向窗口——条数开销与排队时延两侧夹逼

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/transfer_burst_volume_double_sided_window.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

单条搬运指令承载的体量存在两侧约束。偏小侧：体量越小、条数越多，每条指令的固定开销（发射、地址计算、命令构造）累积，性能稳定地变差——这是确定性损耗。偏大侧：单条体量越大，多个核同时发出大请求进入同一搬运子系统，单请求的服务时延与等待期被拉长，核间完成时刻散开，同一配置多次运行的耗时出现明显抖动——这是不确定性损耗。

于是最优带在两侧之间：既不能碎到条数开销主导，也不能大到并发排队主导。带的位置由"条数开销 × 单请求排队时延"两侧的实测曲线交点决定，可以分两步扫描：固定总数据量、按对半或倍增改单条体量，看结果是"稳定地慢"（落在偏小侧）还是"不稳定"（落在偏大侧）；再扫片上缓冲容量，找抖动阈值——若实现让容量变化带动单次体量变化，实测可出现抖动阈值；应以固定并行度的重复采样确认。

落地时有两条经验：其一，若单次体量受容量限制，可尝试拆小单次体量并用双缓冲覆盖延迟，但需单独计入额外槽位和命令开销；其二，条数增加带来的指令开销不能靠牺牲对齐换取，尾块与掩蔽仍需完整。

实测口径补充：接收段耗时与体量可写成线性式（有斜率与截距），双侧窗口按该线性式拟合标定；另一处实测把最小搬运量与缓存行对齐两侧夹逼，得到的最优步长与「按对齐取大步长」的先验相反——先验只是方向提示，带的位置必须实测。上界侧还有一条独立账：单次搬运放大后条数下降，但单条周期反而上升（次数账与周期账不能互相代替）。体量被写死的路径，改用重切分块来恢复可调性。

## 2. 性能问题模式

- 同配置重复运行耗时离散，且单条搬运指令的体量很大、条数很少。
- 或反例：条数极多而单条极短，性能稳定地低于对照。
- 在相同并行度下，增加缓冲同时放大单次搬运时，实测可能放大耗时离散度；容量本身不是充分判据。
- "体量减半即稳定"与"条数增到十几、几十即稳定地慢"两种对照同时成立。
- 单次搬运放大后条数下降而单条周期上升——「次数减少」与「周期下降」是两笔账，不能互相代替。

## 3. 正确性红线

- 减小单次体量会改变切分，须回归尾块对齐与掩蔽。
- 体量最优带以实测标定，不得跨代或跨数据格式外推。
- 增加条数不得以牺牲地址对齐为代价。
- 「按对齐取大步长」的先验不得直接套用：实测出现过相反方向的最优步长，窗口位置一律以本设备的实测曲线为准。

## 4. 泛化条件

适用：搬运受限路径、单条请求体量可调（缓冲容量、切分粒度、块尺寸）。

不适用：计算受限；或搬运体量不由切分决定。

边界：与 [transaction_granularity_effective_bandwidth（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/transaction_granularity_effective_bandwidth/strategy.md) 的分流——那条核算长度是否为包粒度整数倍（包数放大，长度口径）；本条管体量选多大（体量口径），二者可叠加。与 [transfer_request_granularity_matching（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/transfer_request_granularity_matching/strategy.md) 的分流——那条对齐请求粒度与总线事务粒度（窄位宽、跳步场景）；本条处理体量本身的双向窗口。与 [cube_supply_rate_row_block_floor（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/cube_supply_rate_row_block_floor/strategy.md) 的分流——那条由供数速率反解体量下界；本条补出上界（由多核并发排队时延给出）与实测带，两者合起来才构成完整区间。与 [inflight_depth_bandwidth_latency_sizing（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/inflight_depth_bandwidth_latency_sizing/strategy.md) 的分流——那条按时延反推在飞深度；本条给粒度窗口的实测标定，可作为其在飞深度分配后的粒度环节。与 [scattered_small_write_aggregation（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/scattered_small_write_aggregation/strategy.md) 的分流——那条是写侧碎片归并，本条是读侧体量窗口。

## 5. 实施步骤

1. 记录每条搬运指令的体量与条数分布。
2. 固定总数据量扫体量（对半、倍增）与条数，判定当前落在哪一侧。
3. 扫片上缓冲容量找抖动阈值上限。
4. 在两侧约束之间取带内值，复核搬出与尾块。
5. 体量受容量限制时改用双缓冲缩短单次体量。
6. 复测分布，确认稳定在带内最优值附近。
7. 用「接收耗时对体量」的线性式（斜率与截距）拟合双侧曲线并标定带内值；体量被写死的路径改为重切分块以恢复可调性。

## 6. LLM 前置问题

总数据量与片上可用容量是多少、是否已开双缓冲？单条搬运体量与条数分布如何？同配置多次运行是否抖动？把体量减半或条数翻倍时的表现分别是什么？

## 7. 验收标准

同配置多次运行稳定在带内最优值附近、抖动消失；体量偏离带内（两侧）时能复现对应劣化形态（一侧稳定差、一侧抖动），模型可证伪；对齐与尾块回归通过；整体耗时对比基线不劣化。「次数账」与「周期账」分开记录，避免用条数下降掩盖单条周期上升。

## 检索卡（短卡）

动作：将单次搬运体量控制在指令发射开销与排队时延的双向窗口内，避免过碎或过大突发。
适用：搬运受限路径、单条请求体量可调（缓冲容量、切分粒度、块尺寸）。
限制：减小单次体量会改变切分，须回归尾块对齐与掩蔽。
范围：设备搬运请求体量、发射条数和并发排队。
检索词：transfer_burst_volume_double_sided_window、block_granularity_alignment、task_granularity_mismatch、latency_exposure、small_transfer_overhead、fixed_cost_share、latency_distribution、performance_step_change、burst_length。
机会：同配置重复运行耗时离散，且单条搬运指令的体量很大、条数很少。
代价：减小请求会增加发射条数，增大请求可能加重并发排队；两侧都要按目标并行度测量。
