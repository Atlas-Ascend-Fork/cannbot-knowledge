---
type: Optimization
title: "用索引采集指令替代逐行小粒度变换指令，消掉指令有效利用率不足"
description: "逐行方案对每一行发一条变换指令，而这类指令在列方向的有效元素往往只有一个：单条指令的有效载荷仅为其标称能力的很小一部分，指令条数却与行数同阶，向量流水被这些低效指令占满，耗时远超数据量应有的水平。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/index_gather_replaces_low_utilization_line_convert/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：用索引采集指令替代逐行小粒度变换指令，消掉指令有效利用率不足

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/index_gather_replaces_low_utilization_line_convert.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

逐行方案对每一行发一条变换指令，而这类指令在列方向的有效元素往往只有一个：单条指令的有效载荷仅为其标称能力的很小一部分，指令条数却与行数同阶，向量流水被这些低效指令占满，耗时远超数据量应有的水平。

改造是换一条受力方式不同的指令：用地址偏移张量加载来源位置，一条采集指令按索引一次取一批元素，指令条数从按行降到按块；索引表只与行列布局有关，构造一次并跨块复用。配套的同类替换还有：启用同一指令的宽元素档位（宽档能让单条指令承载更多有效数据）。

边界有三处：采集方案要占第三块片上缓冲（输入、索引、输出三块），片上紧张时不适用；索引表若使多个访问落在同一存储体上会引发体冲突，反而变慢；行极短时采集自身也会退化为大量小操作，此时应回到分档路由另选实现。

## 2. 性能问题模式

- 向量流水耗时占比显著高于搬运流水，且被替换指令的单条有效元素数远小于其宽度。
- 指令条数约等于行数；对行数减半的用例耗时也近似减半。
- 换成采集后指令条数下降、向量占比下降。
- 片上三块缓冲的布局成为能否采用的硬约束。

## 3. 正确性红线

- 索引表必须与输入行列与步长严格对应，越界索引会读到片上缓冲之外。
- 索引表构造必须在数据搬入之后、采集之前完成并同步。
- 三块缓冲布局不得重叠；非二的幂与质数轴长、非对齐尾行单独验证。
- 元素宽度决定索引单位（元素还是字节），必须全局统一。

## 4. 泛化条件

适用范围以 SwiGluGrad 的窄行多行合并和 Reg Gather/Scatter 路径为例。按通路选择索引位宽并验证尾行屏蔽、越界和写回覆盖。参见[窄行 Gather 实现](../../../operators/aclnn/nn/activation/swi_glu_grad_950.md)。

适用：被替换指令存在"单指令有效载荷远小于标称能力"的形态（典型为逐行与单线粒度指令）；数据已在片上可按索引取；片上能容纳索引表。

不适用：行长足够使逐行指令本就能打满；片上放不下索引表。

边界：与 [index_staging_and_gather_direction](index_staging_and_gather_direction.md) 的分流——那条讲索引类小数据先落片再访问、并按代价选聚集方向；本条讲"用采集指令替换低利用率指令"这一选型动作，索引落片是其实现细节。与 [bpath_img2col_load（A3）](../cv_a3/bpath_img2col_load.md) 的分流——那条同属单指令塌缩，但受力方是矩阵计算单元的供数；本条受力方是向量变换，判据是被替代指令的载荷利用率。与 [vector_instruction_fill_and_fold（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/vector_instruction_fill_and_fold/strategy.md) 的分流——那条打满掩码与迭代以减少指令条数，本条换指令。与 [ub_bank_staggered_instruction_access](../cv_950/ub_bank_staggered_instruction_access.md) 的分流——那条错开采集指令内的访问落点，是本条的前置约束。

## 5. 实施步骤

1. 打点确认被替换指令的单条有效载荷与总条数（是否约等于行数）。
2. 评估采集方案的片上需求（输入、索引、输出三块）。
3. 按每行首元素在源数据中的偏移生成索引表，只构造一次并跨循环复用。
4. 用一条采集指令完成一批元素，配平批长与重复次数参数。
5. 尾行单独处理；评估存储体冲突风险。
6. 复测向量占比与单算子耗时。

## 6. LLM 前置问题

被替换指令的单条有效载荷是多少、条数是否与行数同阶？片上是否有第三块空间放索引表？索引表能否跨块复用（行列布局是否固定）？是否存在存储体冲突风险？

## 7. 验收标准

指令条数从按行降到按块；向量流水占比与单算子耗时下降；逐元素精度一致；片上占用不超预算。

## 检索卡（短卡）

动作：当行转换有效利用率过低时，改用索引 Gather 直接抽取有效元素以减少无效搬运与计算。
适用：被替换指令存在"单指令有效载荷远小于标称能力"的形态（典型为逐行与单线粒度指令）；数据已在片上可按索引取；片上能容纳索引表。
限制：索引表必须与输入行列与步长严格对应，越界索引会读到片上缓冲之外。
范围：片上逐行布局变换与向量 Gather 的索引映射。
检索词：index_gather_replaces_low_utilization_line_convert、instruction_substitution、vector_lane_underutilization、instruction_overhead、pipe_busy_share、transaction_fill_ratio、instruction_count、onchip_footprint。
机会：向量流水耗时占比显著高于搬运流水，且被替换指令的单条有效元素数远小于其宽度。
代价：索引表构造必须在数据搬入之后、采集之前完成并同步。
