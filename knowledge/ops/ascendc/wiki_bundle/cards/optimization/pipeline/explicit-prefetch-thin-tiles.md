---
title: 轻计算 tile 循环里 TQue 预取不重叠：消费上一块前先发射下一块搬运
summary: 逐 tile 循环里每 tile 的向量计算很轻（几千周期量级）时，发射后入队的 TQue 自动预取不能让 MTE2 与 VEC 重叠，msprof 显示 mte2 与 vec 占比都偏低。改成显式异步发射：进入循环前发射 tile 0，循环体内先发射 tile t+1 的搬运、再消费 tile t。只加深队列深度无效，轻计算下实测反而退化 7%。
use_when:
  - msprof 里 aiv_mte2_ratio 低于 0.5、aiv_vec_ratio 低于 0.75，每 tile 计算只有几千周期
  - 把 IN_QUE_DEPTH 从 2 调到 4 后性能反而回退
  - 逐行 tile 循环是 Cast、Abs、ReduceMax 这类轻计算组合，搬运等待暴露
platforms: [agnostic]
exec_model: [simd]
scope: [kernel]
tags: [domain/data-movement, symptom/perf-regression, mechanism/double-buffer, technique/ab-compare, technique/probe, api/DataCopy, api/EnQue, api/IN_QUE_DEPTH, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ol_115_manual_prefetch_mte2_vec_overlap.md
---

# 轻计算 tile 循环里 TQue 预取不重叠：消费上一块前先发射下一块搬运

## 适用条件

- 逐行或逐 tile 的轻计算循环 kernel：每 tile 向量计算约 4 到 8 千周期（如 4096 个元素上的逐元素运算加一次归约），队列深度为 2，msprof 显示 aiv_mte2_ratio < 0.5（MTE2 空等暴露）、aiv_vec_ratio < 0.75（VEC 利用不足）。
- 来源未注明实测芯片与 CANN 版本，证据是一个两遍 tile 循环的动态量化算子在单个 shape 用例上的 A/B；字段阈值与收益幅度在目标平台复核后再用。
- 不覆盖计算量重的 tile 循环（计算本身能盖住搬运时，TQue 自动预取够用），不覆盖 Cube 通路。

## 要点

**判别。** 先用 msprof 的两个占比字段确认搬运没有被盖住：aiv_mte2_ratio < 0.5 说明 MTE2 大量空等，aiv_vec_ratio < 0.75 说明 VEC 利用不足；再确认每 tile 计算确实轻（几千周期量级）。两者同时成立才是本问题的形态：发射与消费在迭代内仍是顺序的，队列里的下一块没有被提前搬。

**改写成先发后用。** 进入循环前发射 tile 0 的搬运并入队；循环体内先发射 tile t+1 的 GM 搬运并入队，再消费 tile t（它的搬运在上一迭代已发出），发射与轻计算重叠：

```cpp
// 预发射：进循环前发 tile 0
xQue.AllocTensor<T>();
DataCopy(buf0, gmIn + r * stride, tileBytes);
xQue.EnQue(buf0);

for (int32_t t = 0; t < tileCount; ++t) {
    if (t + 1 < tileCount) {              // 先发射下一块
        xQue.AllocTensor<T>();
        DataCopy(bufNext, gmIn + r * stride + (t + 1) * tileBytes, tileBytes);
        xQue.EnQue(bufNext);
    }
    LocalTensor<T> in = xQue.DeQue<T>();  // 再消费当前块
    // Cast、Abs、ReduceMax 等轻计算，与上一块的搬运在途窗口重叠
    xQue.FreeTensor(in);
}
```

两遍结构（pass 2 的量化发射循环）同样适用：消费 tile t 时发射它的下一块。

**加深队列不是替代。** 只把 IN_QUE_DEPTH 从 2 调到 4，发射与消费在迭代内仍然顺序执行时没有收益；轻计算 kernel 上有实测反例，仅加深深度性能回退 7%，已回退。两条路互补：先保证发射时点在消费之前，深度才有意义。

**预期适用面。** 同为轻计算逐行 tile 循环的组合都可能受益：softmax（Exp、Sum、Div）、layer norm（两次 Sum 加缩放）、L2 范数（平方和、开方、缩放）、逐元素量化（Cast、Muls、clamp）。这些属机制推断，未逐一实测。

## 验证与边界

- 单 shape 用例的 A/B（动态量化算子，shape [4096, 11008] fp16）：改写前 aiv_vec_ratio 0.700、aiv_mte2_ratio 0.480、时长 227us；改写后 aiv_vec_ratio 0.861（超过 CANN 库实现的 0.82）、aiv_mte2_ratio 0.622、时长 182us（-20%）。同条件 A/B 相对库实现的均值从 0.339 升到 0.609（+79.6%）。精度用例全过，逐位一致的用例数从 3 升到 7。
- 单算子单用例观测，来源未注明芯片与 CANN 版本；换平台、换算子先复测占比与时长。
- 只验了深度 2 的基线；更深的基线深度与更重的计算密度未测。
- 预取深度的定尺上限与片上余量约束见[预取深度按片上余量定尺](prefetch-depth-limits.md)；msprof 字段与口径见 [msprof 单次只采一个 kernel](../profiling/msprof-collection-csv-fields.md)；队列深度与缓冲份数的核对见[队列深度与物理缓冲份数是两回事](../../implementation/sync-and-pipeline/tque-depth-double-buffering.md)。

## 来源与关联

- 来源：ol_115_manual_prefetch_mte2_vec_overlap.md（`ops/ascendc/optimizations/`），支持判别阈值、先发后用模板、全部 A/B 数字与"只加深深度反而退化"的反例。
