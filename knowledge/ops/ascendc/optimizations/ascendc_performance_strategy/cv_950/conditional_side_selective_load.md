---
type: Optimization
title: "按批内一致的选择条件只搬所需输入"
description: "按掩码择一的操作中，整批选择一致时只搬所需的一侧，以降低冗余输入流量。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/conditional_side_selective_load/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：按批内一致的选择条件只搬所需输入

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/conditional_side_selective_load.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

剖析确认双路搬入是瓶颈后，按真实广播索引判断同一次搬运批次是否全部选择同一侧。全真或全假时，只发对应侧的请求。混合掩码保留双路路径；若尝试按选择分组后分别搬运，计入索引、重排及新增请求的开销。

## 2. 性能问题模式

剖析显示左右输入每批都搬入，而广播后的掩码在部分批次只有一个取值。分别统计一致批、混合批、实际搬运字节和跨行复用。

## 3. 正确性红线

- 分组按广播后的真实取值确定，同时保留数据、掩码和输出索引的对应关系。不能按第一元素的选择推断整批。
- 基线两侧搬运量相同、取消的一侧在本批完全不用且未被其他行复用时，输入流量上限可减半。其他情况按实际事务和附加成本核算。
- 尾核、非对齐地址和粒度按目标搬运接口处理。

## 4. 泛化条件

适用范围限于发起 GM→UB DataCopyPad 前即可由已有元数据证明整批选择一致的路径。保持混合批路线与尾段，复用数据仍按实际消费者处理。参见[GM→UB 搬入合同](../../../apis/simd_api/basic_api/memory_vector_compute/data_move/data_copy_pad_gm_to_ub.md)。

适用于掩码择一且广播后存在整批一致取值的路径。混合掩码沿用原路径。对跨行复用显著、两路均需消费或目标指令无法表达合法批次的情况保留原实现。

## 5. 实施步骤

1. 按实际广播索引划分搬运批。统计整批为真、整批为假、混合及输入复用。
2. 仅对整批同值走单侧搬运，为混合、非对齐或尾批保留合法路径。
3. 逐元素对照输出并计入额外判定、重排和搬运事务，确认端到端收益。

## 6. LLM 前置问题

被选数据是否会被多行复用？掩码的广播轴结构是什么？线程数与元素对齐关系如何？

## 7. 验收标准

覆盖全真、全假、混合掩码及多个输出复用输入的情况。对照每个输出、实际搬运字节数和 kernel 耗时，计入分组开销。

这些验证须在目标设备和 SDK 上完成。证据缺失、正确性不通过或端到端无收益时，保留原路径。

## 检索卡（短卡）

动作：先按真实广播映射解析掩码，再搬所需数据。
适用：发起 GM→UB DataCopyPad 前即可由已有元数据证明整批选择一致的路径。
限制：按真实广播索引判批。混合批走原路径，保留输出映射和共享输入。
范围：条件选择的输入搬运，保持输出语义。
检索词：conditional_side_selective_load、掩码选择、广播、transfer_bytes、尾核。
机会：源码和采集证实未选输入的事务占据关键路径。
代价：分歧、短事务和掩码解析可能抵消节省。
