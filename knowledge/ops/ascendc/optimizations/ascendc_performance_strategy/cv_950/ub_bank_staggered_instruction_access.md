---
type: Optimization
title: "错开单指令内的 UB 多块访问"
description: "同一指令内多个 UB DataBlock 读或写集中落在同一 bank/group 时，调整访问方向或临时块间距，并由消费者恢复逻辑布局。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/ub_bank_staggered_instruction_access/strategy.md
  role: supporting
created_at: "2026-12-02T06:22:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：错开单指令内的 UB 多块访问

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/ub_bank_staggered_instruction_access.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

Bank 映射取决于芯片架构和地址。一条指令发出多个 DataBlock 时，若有效地址集中到同一 bank/group，多个读请求或写请求会排队。可调整访问顺序或块间距，令请求分散。块间距以目标 DataBlock 大小、Bank/group 数量、地址交织和端口规则为依据推导；若原间距让多个请求重复落到同一位置，可把增加一个 DataBlock 的间隔作为候选，再逐地址验证，不能假定该调整必然分散请求。若统一缓冲暂存布局因此带空洞，后续阶段必须按新源步长读取，最终逻辑布局仍保持不变。

分散原则由目标 bank/group 映射、端口与同拍读写规则决定：分别列出读读、读写、写写请求，构造并验证可并行落点。不能仅以“不同 bank”或“同一 group”推断无冲突。用目标微基准分离启动开销、计算与冲突等待，不携带来源设备的 bank 数量、页大小或周期作为通用参数。

## 2. 性能问题模式

同一加载或写入指令的有效地址集中在少数 bank/group，并处于关键路径。需根据指令分布模式、mask、repeat 和实际地址列出请求；不能从形状直接推断。滑窗重排在窗口和填充变化时可能迁移冲突，必须同时分析读写地址。原请求已分散时，增加空洞可能只增加占用。

## 3. 正确性红线

- 核对目标芯片的 bank/group 交织方式、端口规则、DataBlock 大小和步长单位；不能把其他芯片的公式直接套用。
- 如改写入布局，联动写地址、repeat/组间/尾块偏移、统一缓冲容量和消费端源步长；如改读取方向，确认元素顺序与后续计算语义不变。
- 检查转置与非转置、尾块、mask、对齐边界、类型转换和不同数据类型；不得越界、跨缓冲覆盖或遗漏有效元素。
- 分开测指令读写与整条链路；布局转换、额外搬运或同步开销可能抵消收益。
- 读读、读写、写写的可并行性分别按目标端口与映射验证；已分 bank/group 不等于无冲突。编译开关覆盖的指令和访问模式也须按当前 SDK 核对。

## 4. 泛化条件

适用范围限于已知 UB bank 映射和真实同拍访问的指令组合。分别使用 A3 和 950 的地址映射，按实际 dtype、起点和访问批量测量。参见[A3 UB bank 合同](../../../guides/operator_practice/simd_operator_optimization/memory_access/avoid_ub_bank_conflict/avoid_bank_conflict_npu_arch_2201.md)和[950 UB bank 合同](../../../guides/operator_practice/simd_operator_optimization/memory_access/avoid_ub_bank_conflict/avoid_bank_conflict_npu_arch_3510.md)。

适用：能证实单指令内存在读读或写写冲突，且可调整访问方向或暂存间隔，并有配套恢复方式。不适用：冲突只发生在不同指令的重叠阶段、瓶颈不在该指令、容量不足或芯片映射不匹配。跨指令争用应考虑 [ub_bank_staggered_pipeline_buffers](ub_bank_staggered_pipeline_buffers.md)。

## 5. 实施步骤

1. 从目标设备资料和实际指令参数确定 DataBlock 大小、Bank/group 数量、地址交织、端口规则和步长单位，列出一个 repeat 内的所有有效统一缓冲地址，映射到 bank/group，记录冲突与指令耗时。采集指令体冲突时按请求标识归集同一指令体发出的各请求（不只按地址区间归并），再逐条映射 bank/group。映射暂时查不到时记录未知项；在已确认的容量、对齐和同步约束内构造少量可回退候选，通过精度与同口径 A/B 验证，不套用其他架构常量，也不把实测变快直接认定为 Bank 冲突已消除。
2. 先尝试保持逻辑结果不变的访问方向或块步长；需要带空洞的统一缓冲暂存时，核算全部地址、尾块和分配空间。
3. 让后续统一缓冲→寄存器、统一缓冲→一级缓冲、统一缓冲→GM 等消费者按新布局读取，目标格式仍紧凑；逐块核对首尾地址。
4. 固定其余流水参数对目标与边界 case 做同口径 A/B；不达收益时回退。
5. 按目标设备已确认的读写端口和 bank/group 规则枚举候选布局，逐请求验证；滑窗重排须同时检查读侧与写侧，未知映射不得靠固定口诀认定无冲突。

## 6. LLM 前置问题

目标芯片的映射是什么？该指令同拍访问哪些有效 DataBlock，分别落在哪些 bank/group？冲突是读读还是写写？访问顺序能否调整？空洞增加多少统一缓冲占用，谁负责恢复逻辑布局？

## 7. 验收标准

目标 case 精度和最终布局正确，地址均在界内，尾块与 mask 无误；单指令请求的 bank/group 集中度下降，目标 kernel 的同口径 A/B 有收益且没有明显反向 case。指令等待减少的比例不能直接当作整链加速比。

## 检索卡（短卡）

动作：同一指令内多个 UB DataBlock 读或写集中落在同一 bank/group 时，调整访问方向或临时块间距，并由消费者恢复逻辑布局。
适用：已知 UB bank 映射和真实同拍访问的指令组合。
限制：核对目标芯片的 bank/group 交织方式、端口规则、DataBlock 大小和步长单位；不能把其他芯片的公式直接套用。
范围：单条向量指令的多个 UB DataBlock 地址与 Bank 分布。
检索词：ub_bank_staggered_instruction_access、bank_conflict_avoidance、bank_conflict、ub_access_stall、bank_conflict_count、ub_stall、kernel_duration。
机会：采集定位到 bank_conflict、ub_access_stall 位于关键路径，且可通过 bank_conflict_count、ub_stall、kernel_duration 直接验证改善。
代价：如改写入布局，联动写地址、repeat/组间/尾块偏移、统一缓冲容量和消费端源步长；如改读取方向，确认元素顺序与后续计算语义不变。
