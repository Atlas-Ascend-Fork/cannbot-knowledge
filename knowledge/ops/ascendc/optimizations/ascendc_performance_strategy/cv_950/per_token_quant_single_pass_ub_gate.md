---
type: Optimization
title: "Per-token 单遍 UB 量化的行级合同与容量门禁"
description: "Per-token INT8 量化只生成一个覆盖完整逻辑行的 scale，按对齐后的 UB 活跃峰值选择一次搬入或两遍分块。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.tiling, topic.implementation.synchronization]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/a5/per_token_quant_single_pass_ub_gate/strategy.md
  role: supporting
created_at: "2026-12-02T06:33:00Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["950"]
---

# 性能优化策略：Per-token 单遍 UB 量化的行级合同与容量门禁

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 950。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/per_token_quant_single_pass_ub_gate.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

per-token（逐逻辑行）量化要求每条完整逻辑行只产生一个 scale，归约域覆盖完整逻辑宽度 Q。若把一行分成多个 chunk 处理，每个 chunk 各自算 scale 就会破坏「行级唯一 scale」的语义，必须在统计完成后才能输出。

当完整逻辑行、量化输出 staging、归约临时空间和 scale 能同时放进 UB 时，可以走单遍路径：

1. 每行只执行一次 GM→UB；
2. 在一个连续的 Vector scope 内完成全行 absmax、scale 计算和 INT8 量化；
3. 写 `y[m, 0:Q]` 与 `yScale[m]`。

收益来自一次搬运、一次统计、无第二遍重读，且 scale 通过寄存器/片上值直接传给量化链。容量门禁以对齐后的同时存活峰值为准，并须满足目标 SDK 和原同步合同。

反事实：分成 chunk 的多遍路径时，整行至少读两遍（统计 + 量化），每遍都有搬运与同步开销；单遍只读一遍。

边界：容量门禁必须覆盖边界前、等于、后一档三种情况，任一不满足就用两遍分块路径（见 [per_token_quant_two_pass_chunked（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/a5/per_token_quant_two_pass_chunked/strategy.md)）。Q 是完整逻辑宽度，不是 tile/chunk 宽度；上游是 GLU 且合同明确输出宽度减半时才可 `Q=N/2`，普通 MatMul 用完整 N。Clamp 顺序（div 前/后）、饱和范围、RNE 与 NaN/Inf 行为必须由 Golden 冻结。

此卡聚焦行级 ScaleRule 与容量分流。驻留复用的共性机制见[单遍 UB 驻留动态量化](../../p_p45_single_pass_ub_resident_dynamic_quantization.md)。

## 2. 性能问题模式

- 每行被读两遍：第一遍统计、第二遍量化。
- 时间线上有两次 GM→UB 搬运与两次同步，但第二遍数据与第一遍完全相同。
- scale 经 UB 或全局内存中转，量化链被拆成多段。
- 行宽处于 UB 容量的临界区，路径选择不稳定。

反向判据：完整行放不进 UB，或上游语义要求 chunk-local scale（此时本身不满足 per-token 合同），则不能用单遍。

## 3. 正确性红线

- 区分 `R=0` 的空 Tensor 与全零值的一行。空 Tensor 不产生行，全零行和非有限值按冻结的 ScaleRule、参考实现与回退分支处理。
- 核对 clamp 在求 scale 的除法前还是除法后。以 amax 为 0.1、scaleMin 为 0.01、quantMax 为 127 为例，两种顺序分别给出约 0.000787 和 0.01；使用原合同的顺序。
- 保持舍入方式、饱和范围、统计前的变换、空／尾行和 NaN/Inf 合同。量化范围遵循 API 或算子声明的合法组合。
- 校验物理地址、对齐和峰值实际占用。容量账未证明合法时走经验证的两遍路径。

## 4. 泛化条件

适用：

- per-token 量化，完整逻辑行与相关缓冲能同时放进 UB。
- 上游已把 FP workspace 生产完成，量化只消费该结果。
- scale 规则、clamp、饱和与特殊值行为可冻结。

不适用 / 需退回：

- 完整行放不进 UB（改用两遍分块）。
- 需要 chunk-local scale（不满足 per-token 合同）。
- 上游尚未完成或量化域无法确认为完整 Q。

与 [per_token_quant_two_pass_chunked（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/a5/per_token_quant_two_pass_chunked/strategy.md) 的分流：两者是同一语义下的容量路由，单遍优先、放不下才两遍。与 [cross_core_epilogue_row_partition](cross_core_epilogue_row_partition.md) 的分流：后者处理 softmax/reduce 的跨核行归约；本条是逐行量化。与 [shared_exponent_pack_fusion](shared_exponent_pack_fusion.md) 的分流：后者处理 MX 共享指数编码；本条是 per-token scale 的量化输出。

## 5. 实施步骤

1. 冻结每条逻辑行的有效宽度 Q、统计对象、ScaleRule、舍入、饱和和特殊值行为。普通 MatMul 的 Q 取完整逻辑 N；GLU 只有在输出合同明确减半时取 N/2。物理 pitch 和 tile 宽度用于寻址。
2. 按实际编排做 UB 账本。逐项算对齐后的整行输入、量化输出暂存、归约临时量、scale 与同一时刻存活的其他缓冲。用各阶段同时存活之和的最大值比较预算，计入队列、尾部填充以及实际保留空间。Host 将该路由与量化参数按同一合同交给 Device。
3. 一次搬入路径先求完整逻辑行 absmax 再用同一 scale 量化所有有效元素。容量超限时，第一遍逐块累积整行统计，第二遍逐块使用整行唯一的 scale。每行输出一份 scale，尾部按真实 Q 写出。

### 行级 scale 示例

以合同声明 `scale = rowAbsMax / 127`、正数按最近偶数舍入的对称量化为例，输入 `[1, 2, 4, 8]` 的全行 scale 为 `8/127`，第二个元素量化为 32。若把 `[1,2]` 当成独立归约域，错误地用 `2/127`，这个元素会变成 127。这个用例可验证两遍分块的统计是否覆盖完整行。

## 6. LLM 前置问题

完整逻辑行、staging、临时空间和 scale 能否同时驻留 UB？Q 是完整 N 还是 GLU 减半？ScaleRule 与 clamp 顺序是什么？空 Tensor 与全零行如何处理？饱和范围与 NaN/Inf 策略是什么？

## 7. 验收标准

固定 Device、SDK、参考实现和允许的精度口径，分别覆盖容量门槛前、等于、后一档，以及空 Tensor、全零行、带 pitch 的非整块、最大值落在最后一个分块、舍入中点与特殊值。比较 scale 和 INT8 输出；若合同要求逐字节一致，以逐字节为验收。单遍检查每行 GM 搬入次数、UB 峰值和端到端耗时。若容量超限或任一正确性项失败，恢复两遍路径。

## 检索卡（短卡）

动作：从 UB 保留已读完整行，完成 absmax、scale 和量化。
适用：目标 UB 可容纳实际在途行和临时区，指令能合法覆盖完整 Q。
限制：整条逻辑行共用一个 scale，保持 clamp、舍入、饱和和特殊值规则。
范围：相同 per-token 规则下的输入重读消除。
检索词：per_token_quant_single_pass_ub_gate、INT8、absmax、scale、UB 容量。
机会：基线第二遍读入的有效内容已在片上。
代价：整行驻留挤占队列和临时区，宽行须回退。
