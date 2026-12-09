---
type: Optimization
title: "按消费段对齐拆分搬运，换取规则向量加载"
description: "按 VF 消费段布置独立对齐的 UB 区间，显式保持有效长度和原输出布局。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/a5/consumer_segment_aligned_split_copy/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：按消费段对齐拆分搬运，换取规则向量加载

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/consumer_segment_aligned_split_copy.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

VF 从同一行的多个分段分别读取数据时，各段在源侧可能连续但目标 UB 中的 pitch/对齐不同。若按整行一次搬运，VF 仍要按段计算偏移，加载可能跨段、非对齐或无法形成规则访问；若每段各自搬运但不补齐对齐，向量加载仍不规整。

改造是按消费段对齐拆分搬运：让每个段在 UB 中独立对齐（必要时少量 padding 或额外 Copy），使满足目标加载约束的 VF 主段能按规则基址读取。尾段仍按有效长度和目标指令边界独立处理。代价是少量额外 DMA 与 UB 占用，收益是向量加载更规整、去掉了跨段索引与边界判断。

反事实：整行搬运时，VF 需要处理段间偏移与边界，加载可能非对齐；按段对齐后，每段加载地址规则，指令更简单。

边界：这是「用搬运换计算规整」的交易。额外 DMA 条数、padding 字节与 UB 占用可能抵消收益；段数很多或段本身很小，交易不划算。CopyIn 的段布局、VF offset 与 CopyOut 的恢复必须三者一致，否则输出错位。源经验是 arch35 的段对齐，具体粒度按目标 API，不能照搬。

## 2. 性能问题模式

- VF 对同一行的多个段做加载，地址/偏移计算复杂，存在跨段或非对齐访问。
- 时间线上向量加载效率低，指令数多但有效 lane 少。
- 每段都做边界判断或 mask，控制开销高。
- 整行搬运后 VF 仍需按段切分，搬运与消费的粒度不匹配。

反向判据：段很少、段很大且已对齐，或额外 DMA 成本高于加载收益，则不需要拆分。

## 3. 正确性红线

- CopyIn 的段边界、padding 区域与 UB pitch 必须与 VF 读取的段布局一一对应。
- VF 的 offset 单位与段基址必须一致（元素/字节不能混用）。
- CopyOut 必须按原段布局恢复，padding 不能被写出或参与结果。
- 各段独立对齐后，段间不得互相覆盖；UB 容量须计全部对齐 pitch、padding 和在途缓冲。读取等搬入完成，复用等最后读者完成。
- DMA 源读取须在合法输入区间，片上 padding 由受支持接口填充。若 VF 会读 padding，须证明其被屏蔽或填入该运算的合法中性值，禁止传播到有效输出。
- 额外 Copy 不能改变数据顺序或 dtype。

## 4. 泛化条件

适用：

- VF 从同一行多段读取，段间偏移导致加载不规整。
- 段数适中，额外 DMA/UB 成本可接受。
- 目标 API 支持所需对齐粒度与 Copy 方式。

不适用 / 需退回：

- 段很少且已对齐。
- 段太小，额外 DMA 与 padding 占比过高。
- UB 容量不足以容纳各段独立对齐后的峰值。
- CopyOut 无法按段恢复原布局。

与 [decrementing_mask_unified_tail](../vec_950/decrementing_mask_unified_tail.md) 的分流：后者改循环内 mask 控制；本条改搬运段的物理 pitch。与 [aiv_prepack_unaligned_nd_to_nz（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/aiv_prepack_unaligned_nd_to_nz/strategy.md) 的分流：后者做整块布局转换；本条只让消费段各自对齐。与 [fixed_segment_vector_epilogue（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/fixed_segment_vector_epilogue/strategy.md) 的分流：后者去索引；本条改变段在 UB 中的物理对齐，可与前者组合。

## 5. 实施步骤

1. 列出 VF 的消费段、每段长度、源偏移与目标 UB pitch。
2. 设计每段的对齐 padding 与独立基址，核算额外 DMA 与 UB 峰值。
3. 实现 CopyIn 分段对齐、VF 段基址读取、CopyOut 按原布局恢复。
4. 保证 padding 不参与结果、不被写出。
5. 覆盖尾段、非对齐段、多段复用与容量峰值。
6. 比较向量加载指令数、有效 lane、额外 DMA 与端到端。

## 6. LLM 前置问题

VF 从同一行读几段、各段长度与偏移是多少？当前加载为何不规整？额外 padding/DMA 的成本多大？UB 峰值是否容纳各段独立对齐？CopyOut 如何恢复原布局？

## 7. 验收标准

向量加载更规整、有效 lane 提升，端到端改善；输出逐字节一致；尾段、非对齐、多段复用与 padding 处理全部通过；额外 DMA 成本被单列。若成本抵消收益，回退整行搬运。

## 检索卡（短卡）

动作：按 VF 消费段分配独立对齐的 UB 基址，按原布局写回有效内容。
适用：arch35 案例中的分段 pitch 导致 VF 加载不规整，且目标 Copy 接口支持合法分段。
限制：检查单位、有效尾长、padding、槽复用与 CopyOut 输出映射。
范围：CopyIn 与 VF 消费段之间的片上布局。
检索词：consumer_segment_aligned_split_copy、VF、UB pitch、分段 Copy、DMA 事务。
机会：不规则段基址使向量加载指令或无效 lane 偏多。
代价：对齐空隙会抬高峰值 UB 并增加 Copy 数量。
