---
title: Counter 模式一次调用替代手算 repeatTimes 与尾块分支
summary: 向量调用前手算 repeatTimes 加主尾块分支，每次 tile 迭代要做约 20 次标量除法取模与比较。SetMaskCount 后 mask 直接传总元素数、repeatTimes 填 1，一次调用由硬件内部展开，Scalar 与 Vector 耗时同时下降；结束必须 ResetMask，归约类 API 不在确认过的支持列表里。
use_when:
  - 热点调用前有 repeatTimes = dataSize / FULL_MASK 和 if (tailSize > 0) 两段
  - profiling 里 scalar_time 占比高，热点只是 Add、Mul 这类规整向量调用
  - SetVectorMask 编译报 no matching function，或 Counter 段结果全 0、NaN
  - 退出 Counter 后没调 ResetMask，后续模块的向量行为变得异常
platforms: [a2]
exec_model: [simd]
scope: [kernel]
tags: [domain/compute-vector, mechanism/repeat-mask, mechanism/scalar-bound, api/SetMaskCount, api/SetVectorMask, api/ResetMask, api/MASK_PLACEHOLDER, api/Add]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p67_vector_counter_mode.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p67_vector_counter_mode.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/operator_practice/simd_operator_optimization/vector_compute/vector_counter_mode.md
---

# Counter 模式一次调用替代手算 repeatTimes 与尾块分支

## 适用条件

- SIMD 基础 API 的规整向量调用，元素数在运行期变化且不恰好落在整数个 repeat 内。Counter 模式需要硬件支持；改造流程与坑表在 910B（a2）上经调优实测闭环，官方文档的正反例与性能对比也出自该平台。
- 数据量固定且不足一个 repeat（如固定 64 个 fp16，一个 repeat）时没有收益；代码段已经有 SetMaskCount 的不要重复改。
- 归约类 API（WholeReduce、BlockReduce、PairReduce 系列）、Brcb、Transpose、GatherMask 不在改造清单确认的支持范围内，处理方式见要点；950 等其他平台使用前先确认 Counter 支持与模板参数形态。

## 要点

**判别。** 代码里出现 `repeatTimes = dataSize / FULL_MASK`、`tailSize = dataSize % FULL_MASK` 加 `if (tailSize > 0)` 尾块分支，且 profile 显示 scalar_time 占比高，就是改造对象。half 每 repeat 128 个元素（256B 除以 2B），fp32 是 64。官方文档的例子：15000 个 half 在 Normal 模式要 117 次主块迭代加 1 次 24 元素尾块迭代，主块设 mask 128、尾块重设 mask 24，这些全靠标量计算，每次 tile 迭代约 20 次标量除法取模与比较。

**改法。**

```cpp
AscendC::SetMaskCount();                                   // 进入 Counter 模式
AscendC::SetVectorMask<DTYPE_X, AscendC::MaskMode::COUNTER>(ELE_SIZE); // 直接传总元素数
AscendC::Add<DTYPE_X, false>(zLocal, xLocal, yLocal, AscendC::MASK_PLACEHOLDER, 1, binaryParams);
AscendC::ResetMask();                                      // 退出，还原 mask
```

- mask 参数填 `MASK_PLACEHOLDER`（值为 0 的占位），实际由 Counter 托管；`repeatTimes` 必须填 1，由硬件内部展开。
- 多条指令共享同一元素数时，一对 `SetMaskCount`/`ResetMask` 包住整条链，中间指令不用重设。每次迭代元素数不同的稀疏场景，把 `SetVectorMask<..., MaskMode::COUNTER>(cur_elem)` 放进循环每次重设。
- 单次设置的元素数上限 2^32-1。元素数为编译期常量时收益退化到 0 到 10%，仍建议改，代码明显变简。

**四个高频坑。**

| 现象 | 原因与修复 |
| --- | --- |
| 结果全 0 或 NaN | 漏了 SetMaskCount() 未激活 Counter，或 repeatTimes 仍填大于 1 |
| 编译报 no matching function SetVectorMask | 模板参数顺序错：dtype 在前、MaskMode 在后 |
| 后续模块向量行为异常 | 漏 ResetMask() 污染了后续代码段的 mask 状态 |
| 精度大幅漂移 | Counter 作用域内调用了不支持 Counter 的 API，先退回 Normal 再调 |

`SetMaskCount` 与 `ResetMask` 必须在同一函数内成对出现，不跨函数、不跨子任务边界。

**不在支持列表的 API 先退回 Normal。** BlockReduceMax/Min/Sum、PairReduceMax/Min/Sum、WholeReduceMax/Min/Sum、Brcb、Transpose、GatherMask/GatherScatter 在改造清单里要求保留 Normal：先 `ResetMask()`（部分写法再补 `SetMaskNorm()`）再调用，调完重新进入 Counter。两份来源在此结论相反：改造清单把 WholeReduce 系列列为不支持，另一份低延迟归约模板却在 Counter mask 下直接调用 WholeReduceSum 并给出收益数据。改造时以所用 CANN 版本的实测为准，拿不准就按保守写法退回 Normal。

**性能边界。** 元素数小于 2×ONE_REPEAT 时 Counter 收益不明显，额外的 SetMaskCount 反而是开销，该段退回 Normal。官方对比数据来自正反例各循环 1000 次的 scalar_time 与 vector_time 曲线，双指标同时下降，文档未给单次调用的绝对数字。

## 验证与边界

- 实测：910B 上消除手算 repeatTimes 与尾块分支后 scalar_time 缩短、代码条数下降；官方文档 1000 次循环对比确认 Scalar 与 Vector 执行时间同时降低。
- Counter 依赖硬件支持，跨平台迁移先确认；模板参数写法可能随 CANN 版本变化，编译错先查参数顺序。
- WholeReduceSum 在 Counter mask 下能否直接用，两份来源矛盾，换版本后用小用例验证再铺开。
- 退出时必须 ResetMask；若后续代码依赖 Normal 模式的固定 mask，再补 SetMaskNorm。

## 来源与关联

- 来源：p67_vector_counter_mode.md（`contrib/ascendc/runbooks/performance/`，与 `contrib/ascendc/optimizations/evolution_strategies/cards/` 下的同名卡），支持改造清单、排除列表、坑表与性能边界；vector_counter_mode.md（`ops/ascendc/guides/operator_practice/simd_operator_optimization/vector_compute/`），支持 15000 个 half 的官方正反例、参数写法与 1000 次循环性能对比口径。
- 折半折叠归约里同样用到 Counter 的进入与退出写法，见[标量归约链改成折叠树加硬件归约](scalar-reduction-vector-tree.md)；标量循环整体向量化的判别见[逐元素标量循环改向量指令](scalar-loops-vector-ops.md)；RegBase 侧掩码计数器的作用域问题见[RegBase 掩码计数器作用域](../../debugging/runtime-faults/regbase-mask-counter-scope.md)；指令吞吐分级见[向量指令吞吐相差约 16 倍](../../optimization/compute-efficiency/vec-instruction-throughput-tiers.md)。
