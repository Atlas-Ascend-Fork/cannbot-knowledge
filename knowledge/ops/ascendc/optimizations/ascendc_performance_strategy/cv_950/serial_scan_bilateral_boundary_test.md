---
type: Optimization
title: "串行边界扫描拆成与前、与后两次独立判定，使每个位置可并行"
description: "判定某位置是否为一段的首或尾时，把依赖前驱状态的串行扫描改写成与前一元素不同、与后一元素不同两次互不依赖的比较，使每个位置可独立判定并并行执行；前提是边界只由相邻元素决定。"
tags: [task.optimization, topic.implementation.pipeline, topic.precision, topic.programming_model.execution_unit.vector]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/serial_scan_bilateral_boundary_test/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：串行边界扫描拆成与前、与后两次独立判定，使每个位置可并行

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/serial_scan_bilateral_boundary_test.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

判定某元素是否为某段的首或尾，天然要与相邻元素比较；常见实现写成串行遍历——每步依赖前一步的状态，无法并行，耗时不随核数或线程数下降，成为整算子的固定瓶颈。该案例中整算子并行效率只有四成余，排序与扫描类串行段是主因。

改造是把串行依赖拆掉：「检测首次出现」是当前不等于前一个，「检测最后出现」是当前不等于后一个；两次比较都只依赖相邻两个元素，每个位置可独立判定，从而可向量化或多线程并行。

反事实：保留串行则该段耗时与核数无关，整算子加速比被它锁死；拆成两次独立判定后，该段随并行度近线性下降，且不再需要维护前缀状态。

边界：拆法的前提是边界只由相邻元素决定；若边界定义依赖更远的历史（多段嵌套、带容量约束的分段），需要另行构造可交换的结合律；并行写同一目标时需按位置归约或分片，并保证内存可见性。

## 2. 性能问题模式

- 某一段的耗时几乎不随核数或线程数变化，整算子并行效率被该段锁死。
- 该段代码形态是「逐元素遍历且依赖前一步状态」的循环。
- 改写为两次相邻比较后，同一段耗时随并行度下降。

## 3. 正确性红线

- 两次独立判定的结果必须与串行判定逐元素一致，首元素、尾元素、全同段、空段等退化情形要专门覆盖。
- 并行写入同一目标时按位置归约或分片，避免竞争；跨分片读取相邻元素时需保证可见性。
- 分片边界处「前一元素、后一元素」的取值定义必须闭合，不得越界。

## 4. 泛化条件

适用范围限于判据只依赖直接相邻元素的有序段首或段尾。边界哨兵和 NaN 比较要求独立验证。参见[相邻元素判定](../../../operators/aclnn/nn/index/unique_dim_950.md)和[向量化邻接判定](../../../operators/direct/nn/index/unique_950.md)。

适用：分段、直方图、去重、前缀类扫描中「边界由相邻元素决定」的判定段。

matmul 家族的迁移路径：分组矩阵乘的变长分组边界判定——由分组列表展开每组起止，可从串行扫描改为两次相邻比较并按分片并行；量化矩阵乘的逐组参数边界判定；矩阵乘的批分段边界判定。

不适用：边界定义依赖非相邻历史；数据量很小、串行成本可忽略。

分流：与 [collect_phase_serial_scaling](../vec_950/collect_phase_serial_scaling.md) 同属串行段修复，但对象是边界扫描的依赖消除而非归集树；「首次出现与最后出现」的等价改写与 [single_pass_statistics_equivalence（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/single_pass_statistics_equivalence/strategy.md) 互为镜像；下游计数的聚合见 [atomic_aggregate_before_commit（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/atomic_aggregate_before_commit/strategy.md)。

## 5. 实施步骤

1. 定位串行扫描段，写出判定对前驱的依赖关系。
2. 改写为「与前一个比较、与后一个比较」两次独立判定。
3. 用向量化或多线程实现两次判定，处理好分片与边界。
4. 逐元素对拍串行版本，含全同段、空段、单元素等退化情形。
5. 复测该段耗时随并行度的变化，确认整算子并行效率提升。

## 6. LLM 前置问题

该扫描的边界定义是否只依赖相邻元素？并行实现的分片边界如何取、首尾元素谁判定？退化情形（全同段、空段）如何保证一致？下游计数与直方图如何衔接，是否需要另一次归约？

## 7. 验收标准

该段耗时随并行度近线性下降；逐元素与串行结果一致；无竞争写入；整算子并行效率提升。

## 检索卡（短卡）

动作：串行边界扫描拆成与前、与后两次独立判定，使每个位置可并行。
适用：判据只依赖直接相邻元素的有序段首或段尾。
限制：两次独立判定的结果必须与串行判定逐元素一致，首元素、尾元素、全同段、空段等退化情形要专门覆盖。
范围：分段扫描的首尾标记与相邻元素比较。
检索词：serial_scan_bilateral_boundary_test、algorithm_restructuring、dependency_stall、stage_time_share、behavioral_equivalence、core_utilization。
机会：某一段的耗时几乎不随核数或线程数变化，整算子并行效率被该段锁死。
代价：首尾判断独立化会增加相邻数据读取；稀疏边界或短段场景可能无法摊薄代价。
