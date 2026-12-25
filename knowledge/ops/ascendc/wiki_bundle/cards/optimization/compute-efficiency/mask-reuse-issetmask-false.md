---
title: 连续向量计算掩码相同时 isSetMask 传 false，复用全局掩码
summary: A2、A3 上连续多次调用 Adds、Muls 这类向量计算且掩码配置相同时，每次调用默认执行 SetMaskCount、SetVectorMask、ResetMask、SetMaskNorm 四步掩码设置。在所有连续计算之前用 SetVectorMask 设一次全局掩码，后续调用的 isSetMask 参数传 false，接口跳过内部掩码设置。四步各约 1 cycle，连续 180 次 Adds 可省 720 cycle，计算规模小时相对收益更明显。
use_when:
  - 连续多次调用 AscendC::Adds、AscendC::Muls，每次的掩码长度、掩码值和掩码模式都一样
  - 小数据量 kernel 耗时里掩码设置的固定开销占比高，向量计算本身很短
  - 想知道向量计算接口的 isSetMask 参数什么时候可以传 false
platforms: [a2, a3]
exec_model: [simd]
scope: [kernel]
tags: [domain/compute-vector, mechanism/repeat-mask, api/SetVectorMask, api/SetMaskCount, api/ResetMask, api/SetMaskNorm, api/isSetMask, api/Adds]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/operator_practice/simd_operator_optimization/vector_compute/mask_reuse_optimization.md
---

# 连续向量计算掩码相同时 isSetMask 传 false，复用全局掩码

## 适用条件

- Atlas A3 系列、Atlas A2 系列产品上，SIMD 基础 API 的向量计算接口带有 `isSetMask` 参数。
- 连续执行多个向量计算操作（多次 Adds、Muls 等），并且这些操作共享相同的掩码配置：掩码长度、掩码值和掩码模式一致。
- 计算规模较小时收益更明显：实际计算耗时短，掩码配置的固定开销占总耗时的比例高。
- 掩码配置不相同的连续操作不在适用范围内。

## 要点

**默认每次调用都重设掩码。** `isSetMask=true` 时，每次调用计算接口都启用内部掩码设置，被迫重复执行一整套掩码初始化流程：设置掩码模式 `SetMaskCount`、设置掩码值 `SetVectorMask`、重置掩码 `ResetMask`、重置掩码模式 `SetMaskNorm`。这一系列操作在硬件层面耗费大量 cycle，在高频计算中拖慢整体执行效率。

**改法是一次性全局配置，后续复用。** 掩码配置保持不变时，在所有连续计算操作执行之前调用一次 `SetVectorMask`，完整设置全局掩码；随后所有向量计算接口调用的 `isSetMask` 参数都设置为 `false`，指示接口跳过内部掩码设置流程，直接复用已预置的全局掩码状态。repeat、stride 等其余参数照常传递。

**能省多少。** `SetMaskCount`、`SetMask`、`ResetMask`、`SetMaskNorm` 四个接口每个调用耗时 1cycle，连续调用 180 次 Adds 计算接口共节省 4×180 = 720cycles。按自己的调用次数乘 4 估算。

**和 Counter 模式的区别。** Counter 模式用 `SetMaskCount` 加 mask 传总元素数，省的是手算 repeatTimes 和尾块分支；这里的改动只省掩码设置这一段，每次调用的 repeat、mask 值不变。两种做法针对的开销不同。

## 验证与边界

- 适用产品、改法和 cycle 数出自官方指南。720cycle 是指南给的理论分析，没有附实测耗时，端到端收益按算子成对测量。
- 指南只列出 Atlas A3、A2 系列产品；其他产品先核对接口是否有 `isSetMask` 参数及其默认行为。
- `isSetMask=false` 的前提是全局掩码已经按本段的掩码配置设置好。指南没有说明序列结束后怎样恢复掩码状态，后面的代码依赖默认掩码时先核对。
- 计算规模大时掩码设置的固定开销占比低，这项改动的收益有限。

## 来源与关联

- 来源：mask_reuse_optimization.md（`ops/ascendc/guides/operator_practice/simd_operator_optimization/vector_compute/`），支持适用产品、改法与 cycle 估算。
- 用 Counter 模式一次调用替代手算 repeatTimes 与尾块分支的做法见[Counter 模式一次调用替代手算 repeatTimes 与尾块分支](../../implementation/compute/vector-counter-mask-free.md)。
- 向量指令本身的吞吐差异见[向量指令吞吐相差约 16 倍](vec-instruction-throughput-tiers.md)。
