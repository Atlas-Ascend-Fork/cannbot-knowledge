---
title: 标量归约链改成向量归约：Level 2 API、对折折叠与低延迟组合
summary: for 循环里逐元素累加或找最大值时改用 ReduceSum/ReduceMax 硬件树归约；超过一个 repeat（fp32 为 64 元素）先对折折叠到 64 以内再 WholeReduce，折叠各级之间要屏障；大数据量先用 Add 二分折半到 256B 以内再收尾。标量 GetValue 找行最大每次约 10 个标量周期，全部可省。
use_when:
  - 热点循环里写着 sum += x[i] 或 if (x[i] > max) max = x[i]
  - 逐行找最大值用 GetValue 逐元素扫，行数乘行宽在几千以上
  - WholeReduceSum 直接吃几千个元素，单次调用延迟明显偏大
  - ReduceSum 的标量输出 GetValue(0) 拿到错误数据
platforms: [a2, a3]
exec_model: [simd]
scope: [kernel]
tags: [domain/compute-vector, mechanism/scalar-bound, mechanism/repeat-mask, technique/vectorize-scalar, api/ReduceSum, api/ReduceMax, api/WholeReduceSum, api/WholeReduceMax, api/GetValue, api/PipeBarrier, api/SetMask, api/DivCeil]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p94_scalar_reduction_to_vector.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/p_p47_half_interval_tree_reduction_in_place.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p68_low_latency_reduction.md
---

# 标量归约链改成向量归约：Level 2 API、对折折叠与低延迟组合

## 适用条件

- SIMD kernel 内的归约热点：标量累加或找最大循环、每行一次的行归约、大数据量下 WholeReduce 的延迟问题。数字口径为 fp32。
- 实测平台：Level 2 API 的收益数据与低延迟组合在 910B（a2）；对折折叠的参考实现在 A3 家族（V220）的 FA kernel 上验证。950 上机制成立但无单独实测，采用前先验证。
- 不覆盖多行合批归约、带索引归约与 RegBase 写法（见来源与关联）；fp16/bf16 的单 repeat 容量与 fp32 不同，数值按 dtype 换算。

## 要点

**判别。** 三类热点：`for(i) sum += x[i]` 或 `if (x[i] > max) max = x[i]` 的标量归约循环，每次迭代只处理 1 个元素；逐行 GetValue 找行最大，S×D 次 GetValue 每次约 10 个标量周期，标量管被空耗；数据量上千仍直接 WholeReduceSum，count=30000 时约 242 cycles。

**第一层：Level 2 归约 API。** `ReduceSum`/`ReduceMax` 内部是硬件树归约：

```cpp
AscendC::ReduceSum<float, true>(scalarLocal, xIn, reduceTmp, count_spatial);
float sum = scalarLocal.GetValue(0);
```

- 标量输出 buffer 用 TBuf<VECCALC>，至少 64×sizeof(float) 且 8B 对齐，否则 GetValue(0) 返回错数据；reduceTmp 工作区按 8KB 起配。
- isTail 参数在数据可能不足一个 repeat 时设 true；精确整除时设 false 性能更好。
- 两次归约共用标量槽时，先 GetValue(0) 取走结果再发起下一次，否则结果被覆盖。
- in-place 平方 `Mul(xIn, xIn, xIn, n)` 会改原始输入，后续还要用原始值先拷贝。
- 收益：归约维 1024 以上 3 到 5 倍，64 到 1024 为 1.5 到 3 倍，小于 64 收益递减，改走标量与向量混合调度。

**第二层：超过一个 repeat 先对折折叠。** WholeReduceSum/WholeReduceMax 单次只处理 64 个 fp32。n>64 时对折：取不大于 n 的最大 2 的幂为 body，把尾部 `Add`/`Max` 进头部，body 大于 64 时反复对折，最后 64 个元素交给一次 WholeReduce。O(log2 D) 条向量指令，原地执行不占额外缓冲，但源数据被破坏，后续还要用先拷贝；count 为 0 要提前返回（Max 返回 -FLT_MAX，Sum 返回 0）。尾块按 8 个 fp32（32B）对齐向上取整，多读的垃圾是已折叠过的旧数据，max-with-self 或 add-into-self 幂等，不改变结果。

四个不能省的细节：折叠各级之间加 `PipeBarrier<PIPE_V>`，否则上一级写未退休下一级就发读，静默竞争；count 不超过 64 的直通路径先 `SetMask<float>(count)`，否则 WholeReduce 吃满 64 lanes 读到越界垃圾；GetValue 之前要 V_S 事件（FetchEventID(HardEvent::V_S) 加 SetFlag/WaitFlag）；函数返回后 mask 停在 64 状态，下游向量指令需要别的 mask 要重设。

**第三层：低延迟组合。** 先用 `Add` 二分折半到 256B 以内再 WholeReduceSum，替代纯 WholeReduceSum：折半宽度 halfNum = DivCeil(totalNum, 16) × 16 必须是 16 的倍数（向量指令对齐要求）；half 的单 repeat 容量按 256B/2B=128 算；不超过 64 个 float 时直接 WholeReduceSum，二分没有收益；`Add` 的 dst 与 src 重叠时确认 in-place 语义，拿不准用独立 buffer。折半段常配 Counter 模式（SetMaskCount 进入、ResetMask 加 SetMaskNorm 退出）；该模板在 Counter mask 下调用 WholeReduceSum，与另一份把 WholeReduce 系列列为不支持 Counter 的改造清单矛盾，处理见 Counter 模式的卡片。

**混合变体。** Vector Reduce 结果再做小规模标量聚合（跨 channel 累加）时，在 scalarLocal 上累加、最后一次性取用；GetValue 标量操作数驱动的 matvec 要整体改成向量链，标量占 45%、每次 8.7us 的实例就是这么消掉的。

## 验证与边界

- 实测：910B 上 GroupNorm 用 ReduceSum 替代 sum 与 sum_sq 标量循环，geomean 1.84x；242 cycles 为单次观测。A3 家族折叠参考实现覆盖 S=64 到 1024 的行归约共 13 个 shape，max_abs ≤ 1.5e-5 全部通过。
- 对折折叠按 2 的幂索引定序，归约顺序固定、天然确定；换成分段或其他结合顺序后确定性结论不再适用。
- 950 上无单独实测；fp16/bf16 的折叠容量按 dtype 换算，不能照抄 64 这个数。
- 逐次 ReduceMax 选 top-k 是已证伪的路线（握手开销大），选 k 应走硬件排序，见关联卡。

## 来源与关联

- 来源：p94_scalar_reduction_to_vector.md（`contrib/ascendc/optimizations/evolution_strategies/cards/`），支持 Level 2 API 用法、buffer 约束、混合变体与收益区间；p_p47_half_interval_tree_reduction_in_place.md（`ops/ascendc/optimizations/`），支持对折折叠结构、四个细节与 A3 验证数据；p68_low_latency_reduction.md（`contrib/ascendc/runbooks/performance/`），支持低延迟组合、对齐约束与 Counter 进入退出。
- 多行独立归约的合批形态见[多行独立归约合批](multi-row-strided-reduce-repeat.md)；带索引的归约见[950 RegBase 的 datablock 归约与带索引的 ReduceMax](regbase-datablock-reduce-calindex.md)；Counter 模式的进入退出与归约 API 的口径矛盾见[Counter 模式一次调用替代手算 repeatTimes 与尾块分支](vector-counter-mask-free.md)；选 k 走硬件排序见[硬件排序与 TopK 高阶 API 替代标量排序、逐次选择](hardware-sort-topk-primitives.md)。
