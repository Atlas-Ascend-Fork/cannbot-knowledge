---
type: Optimization
title: "用现成的分布统计判定恒等轮次并整轮跳过"
description: "按固定位数分轮推进的算法，轮数由位宽决定、与数据分布无关。当值域远小于位宽时，高位对应的若干轮是恒等置换：分布统计单桶满聚，重排不改变任何元素的位置，但每轮仍付全量读、全量写与全核同步——纯浪费，且同步次数随轮数线性累积。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.implementation.synchronization, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/constant_digit_pass_elimination/strategy.md
  role: supporting
created_at: "2026-12-02T02:10:00Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：用现成的分布统计判定恒等轮次并整轮跳过

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/constant_digit_pass_elimination.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

按固定位数分轮推进的算法，轮数由位宽决定、与数据分布无关。当值域远小于位宽时，高位对应的若干轮是恒等置换：分布统计单桶满聚，重排不改变任何元素的位置，但每轮仍付全量读、全量写与全核同步——纯浪费，且同步次数随轮数线性累积。

改造是让有效轮数由值域驱动而非位宽驱动：在轮开始前复用该轮本就要算的分布统计，判断"最大桶计数等于元素总数"；为真则跳过该轮的重排与同步。

反事实：不跳过则无效轮的全量读写与栅栏全部白付，值域越窄浪费比例越大（浪费比例即恒定位数占总位数之比）。

边界：判定必须基于运行期统计（不能靠调用方声明值域）；跳过必须可证明为恒等置换，而不是概率上的近似；跳过后剩余轮的位序组合仍须覆盖全部有效位；顺序语义（低位先行的多趟结构）不得破坏；不适用于"每轮都会改变后续轮数据可达性"的算法。

## 2. 性能问题模式

- 多趟算法耗时与值域、数据分布无关，窄值域与宽值域耗时相同。
- 每轮固定全核同步，同步次数随轮数线性累积。
- 分布统计出现单桶满聚的轮次，仍在下游付全量重排成本。
- 有效轮数远小于位宽对应的轮数。
- 退化场景整段跳过：一旦判定该轮无需掩蔽（或无需重排），其统计、搬运与同步整段不再执行——与恒等轮跳过同族的第二种判据形态。

## 3. 正确性红线

- 判定依据必须来自运行期统计。
- 跳过必须可证明为恒等置换（不是"近似可跳"）。
- 跳过后索引与位置的对应关系不得错位；已算出的统计量不得被后续轮次误用。
- 承载核状态与工作区初始化的清零指令不得一并删除。

## 4. 泛化条件

适用：一切按位或按分桶键分轮推进的算法。

matmul 家族的迁移路径：量化矩阵乘与分组矩阵乘按分组或按高位区间的分趟聚合——某分组或某位区间没有可达数据时整趟可跳；混合专家路由按专家扫描时对空专家整趟跳过。

不适用：每轮都会改变其他轮的输入可达性，或轮次顺序不可交换。

分流：与 [source_axis_traversal_dedup](source_axis_traversal_dedup.md) 同族但判据不同——那条按来源聚拢遍历复用读数、不跳过掩蔽来源，本条按位分布常量整轮跳过；与 [carry_layer_online_partial_merge](../cv_950/carry_layer_online_partial_merge.md) 的轮次结构互引。

## 5. 实施步骤

1. 列出每轮对应的位或键与轮数的决定方式。
2. 在轮开始前取该位分布统计（若该轮本就要算统计，直接复用为零成本）。
3. 判定"最大桶计数是否等于总元素数"。
4. 为真则整轮跳过，并同步减少对应的全核同步。
5. 记录实际有效轮数与位序，保留边界与数值正确性校验。
6. 打点核对轮数与同步次数是否同步下降。

## 6. LLM 前置问题

轮数由什么决定（位宽、值域还是桶数）？是否已有可复用的分布统计？某轮为恒等置换能否被严格证明（而非概率判断）？跳过后剩余位的组合是否仍完整覆盖有效位？

## 7. 验收标准

窄值域用例轮次下降、耗时下降、结果与参考完全一致；宽值域用例无回归；同步次数与轮次同比例下降；对随机数据的判定误报为零。

## 检索卡（短卡）

动作：在基数排序/按位处理中检测值域恒定的高位或无效轮次，直接跳过对应常量位轮次。
适用：一切按位或按分桶键分轮推进的算法。
限制：判定依据必须来自运行期统计。
范围：基数处理各轮的分布统计、稳定重排和输出状态。
检索词：constant_digit_pass_elimination、redundant_compute_elimination、wasted_work、pass_count、sync_count、value_concentration。
机会：多趟算法耗时与值域、数据分布无关，窄值域与宽值域耗时相同。
代价：跳轮判断有开销，并须维护原缓冲交替与输出位置；统计不能证明恒等时保留该轮。
