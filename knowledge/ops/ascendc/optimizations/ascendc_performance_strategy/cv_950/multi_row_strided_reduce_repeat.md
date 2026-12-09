---
type: Optimization
title: 多行步距归约 Repeat 合批
description: 多行独立归约改用带 repeat 和行步距的归约指令一次描述整批行，每 repeat 对应一行、结果按固定目标步距落入独立槽，标量发射与屏障从按行缩为按行块。
tags:
- task.optimization
- topic.programming_model.execution_unit.cube
- topic.implementation.pipeline
- topic.implementation.synchronization
status: stable
sources:
- resource: https://gitcode.com/cann/cannbot-skills/blob/caff8714bf2ad1daef619df998a08e17eb3e9bf9/ops/ascendc-performance-strategy-engine/strategy/cv-A5/26-multi-row-strided-reduce-repeat.md
  role: primary
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/reduce_direction_dn_for_rowwise/strategy.md
  role: supporting
created_at: '2026-11-13T07:22:04Z'
updated_at: "2026-12-09T02:08:45Z"
platforms:
- '950'
---

# 性能优化策略：多行步距归约 Repeat 合批

> 库内状态：`active`。已在 A5 完成全量精度与稳定配对验证，进入可选择策略库。

> 单一优化点：多行独立归约若逐行发射一次归约并逐行插入屏障，改用带 repeat 和行步距的归约指令一次描述整批行，把标量发射与屏障从按行缩减为按行块。

## 1. 原理

行间无数据依赖且片上布局具有固定行距时，一条 repeat 归约可以让每个 repeat 对应一行、结果按固定目标步距落入独立槽。向量引擎内部完成多行归约，只需在整批结果被消费前建立一次依赖。

## 2. 性能问题模式

- 每行一条归约 API，伴随标量回读或逐行屏障。
- 行数大时向量流水利用率不高，但标量和同步开销线性增长。
- 输入行距规则，输出每行只需少量标量结果。

## 3. 正确性红线

- mask、repeat 数、源 repeat 步距和目标 repeat 步距必须按接口单位分别推导。
- 每行有效长度与物理行距不可混用；尾元素不得进入归约。
- 输出槽必须互不覆盖，并满足打包结果的对齐要求。
- 合批后的单次屏障必须覆盖归约写回到后续消费者的真实依赖。
- 超出 repeat、地址范围或片上容量上限时分块执行。

## 4. 泛化条件

适用：多行独立、等长或可统一 mask、固定片上行距、逐行归约发射和屏障主导。

不适用：行长或地址完全不规则；行间有依赖；接口不支持所需数据类型、mask 或步距。

## 5. 实施步骤

1. 从目标架构接口确认 repeat 和步距的单位与上限。
2. 将每行映射为一个 repeat，推导源行距和目标标量槽距。
3. 尾行按有效行数截断，尾列由 mask 截断。
4. 合批归约后只在首个消费者前建立一次必要同步。
5. 对单行、最大 repeat、尾列和多批边界做精度覆盖。

## 6. LLM 前置问题

1. 逐行归约和屏障各发射多少次，是否位于关键路径？
2. 源行距、有效长度与目标槽距分别是多少？
3. 接口的 mask、repeat 和步距单位及上限是什么？
4. 结果写回由哪条流水完成，消费者前需要什么事件？
5. 超上限时的分批边界是否保持行唯一归属？

## 7. 验收标准

- 全量精度通过，覆盖单行、尾列、最大批次和跨批边界。
- 来源验证整体验证加速比 `1.0662x`，两组平衡交替配对同向。
- 剖析确认归约指令数与屏障数按行块收缩，标量发射占比下降。

## 策略候选增补（来源：CV 策略库）

> 以下候选整理自 CV 策略库。机制分析和历史案例的证据以各条来源为准。本次增补未在原卡适用的目标设备和算子上验证这些候选。候选不属于原卡的 `stable` 已验证结论，采用前须按各条边界复核正确性、精度及性能。

以下增补沿用本卡的 A5（平台 ID：950）架构范围。按向量归约接口支持的通道、步距、掩码和数值次序组织行。 历史参数和收益按本卡的对照口径重新标定。

### 同一行归约的通道组织对照

- 候选动作：对原卡支持的独立固定行距输入，在接口允许的范围内比较通道映射，让各并行通道分别维护独立行统计。保持原归约域、后续除法、并发发射方式与接口布局。
- 边界：图示上的按列组织不能把不同逻辑行归约到一起。核对每行有效长度、独立结果槽和后续广播索引；浮点计算顺序如变，按原精度/确定性合同验收。若必须额外转置改变输入布局，脱离此处单项对照。
- 验证：测实发归约指令、依赖停顿和完整耗时，覆盖长短行、尾列与特殊值；原布局或精度不满足、净收益不稳定时保持原 repeat 路径。
- [机制来源](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/reduce_direction_dn_for_rowwise/strategy.md)

## 检索卡（短卡）

动作：多行独立归约改用带 repeat 和行步距的归约指令一次描述整批行，每 repeat 对应一行、结果按固定目标步距落入独立槽，标量发射与屏障从按行缩为按行块。
适用：多行独立、等长或可统一 mask、固定片上行距、逐行归约发射和屏障主导。
限制：mask、repeat 数、源/目标 repeat 步距按接口单位分别推导；尾元素不得进入归约；输出槽互不覆盖满足对齐；超上限分块执行。
范围：多行独立归约的向量发射环节。
检索词：repeat 合批、行步距、目标步距、mask 截断、归约指令、逐行屏障。
机会：每行一条归约 API 伴随标量回读或逐行屏障，行数大时标量同步开销线性增长、向量流水利用率不高。
