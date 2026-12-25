---
title: UB 内向量计算的三类效率损失：手算 repeat/mask、高延迟归约、中间结果写回 GM
summary: 纯 Vector 或 Vector 主导的算子里，性能损失常来自 UB 内部三件事：Scalar 侧为每个向量调用手算 repeatTimes 与尾块 mask，归约反复走高延迟 reduce 指令，连续计算链把中间结果写回 GM 再读回。分别用 Counter 模式、低延迟指令组合、中间结果留在 UB 直通消费来消，不改数学逻辑与对外接口。
use_when:
  - 热点循环里每个向量调用前都有一段算 mask 和 repeat 的标量代码
  - 归约被反复调用、单次延迟高，想换低延迟的指令组合
  - 相邻向量计算之间多出一次 GM 写出再 GM 读回
platforms: [a2]
exec_model: [simd]
scope: [kernel]
tags: [domain/compute-vector, symptom/perf-regression, mechanism/repeat-mask, mechanism/scalar-bound, technique/keep-resident, api/SetMaskCount, api/SetVectorMask, api/ResetMask, api/PipeBarrier]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p84_vector_compute_efficiency_patterns.md
---

# UB 内向量计算的三类效率损失：手算 repeat/mask、高延迟归约、中间结果写回 GM

## 适用条件

- 纯 Vector 或 Vector 主导的算子，瓶颈落在单核 UB 内的向量执行路径：控制指令开销、向量指令延迟或 GM 往返搬运。三类手法都不改变算子数学逻辑与外部接口，不涉及分核策略、跨核同步与跨循环状态管理。
- 策略卡按 A2 平台沉淀，来源未附逐算子实测数字；Counter 模式的硬件与 API 支持随平台与 CANN 版本变化，动手前在目标平台确认。
- 不覆盖 UB 容量不足、核间负载不均这两类外部瓶颈，它们的表现类似，处理方向不同。

## 要点

**判别：按三类损失对号。**

| 损失 | 现场信号 | 处理 |
| --- | --- | --- |
| Scalar 手算 repeat/mask | 热点循环里每个向量调用前都有 repeatTimes 除法、取模与尾块分支 | Counter 模式：SetMaskCount 后 mask 直接传总元素数、repeatTimes 填 1，一次调用由硬件展开 |
| 归约走高延迟指令 | 归约被反复调用、单次延迟高 | 用低延迟指令组合替代单一归约路径 |
| 中间结果写回 GM | 相邻向量计算之间多出 GM 写出与读回 | 计算链的中间结果留在 UB（VECCALC）直通消费 |

**Counter 模式的写法。**

```cpp
// 反例：Normal 模式手算主尾块
uint32_t repeatTimes = dataSize / ONE_REPEAT_SIZE;
uint32_t tailSize = dataSize % ONE_REPEAT_SIZE;
Add(dst, src1, src2, FULL_MASK, repeatTimes, { ... });
if (tailSize > 0) {
    SetVectorMask(tailMask);
    Add(dst + offset, src1 + offset, src2 + offset, tailMask, 1, { ... });
}

// 正例：Counter 模式按总元素数一次性覆盖
SetMaskCount();
SetVectorMask<MaskMode::COUNTER>(eleCount);
Add(dst, src1, src2, MASK_PLACEHOLDER, 1, { 1, 1, 1, 8, 8, 8 });
ResetMask();
```

结束必须 ResetMask 恢复 mask 模式，否则影响后续向量调用；归约类 API 是否支持 Counter 先确认再改。

**代价与前提。** 低延迟归约组合会增加临时缓冲、PipeBarrier 和按 shape 分支，复杂度高于直接调用单个归约 API，先量再换。中间结果留 UB 会延长中间张量的生命周期，链条过长或 dtype 较宽时挤占双缓冲空间，以 UB 预算为准取舍，必要时部分回退。

## 验证与边界

- 三类损失的划分与 Counter 模板出自 A2 平台的策略卡，来源未给逐算子实测数字；每类改动的收益在目标算子上同条件 A/B 后再保留。
- Counter 模式依赖硬件与 API 支持，换平台或换 CANN 版本先确认支持范围；退出时漏调 ResetMask 是最常见的连带故障。
- 低延迟归约组合与 UB 直通都有复杂度代价，不是无条件的改进；UB 预算紧、链条长时部分回退是合理结局。
- 单条手法的完整配方见对应卡片：Counter 模式见 [Counter 模式一次调用替代手算 repeatTimes 与尾块分支](../../implementation/compute/vector-counter-mask-free.md)，归约链见 [标量归约链改成向量归约](../../implementation/compute/scalar-reduction-vector-tree.md)，中间结果驻留见 [SIMD 计算链迁到 RegTensor 驻留](../../implementation/compute/regtensor-resident-compute-chains.md)。

## 来源与关联

- 来源：p84_vector_compute_efficiency_patterns.md（`contrib/ascendc/optimizations/evolution_strategies/cards/`），支持三类损失的划分、Counter 模板正反例与全部代价提示。
- 按算子族的优化范式见 Wiki 优化专题 `optimization/index.md`，可构建模板查 samples（例如 elementwise 的 `vector_efficiency_design.md`）。这张卡只负责判别属于哪一类损失，不展开模板代码。
