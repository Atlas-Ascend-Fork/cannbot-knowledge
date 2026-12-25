---
title: GM 地址按 512B 对齐取带宽，多核同刻访问同一 512B 区会被串行
summary: GM 与片上内存间搬运的带宽效率取决于 GM 地址对齐，官方对比中差距最大时 32B 对齐只达到 512B 对齐的 70%。MTE2、MTE3、Scalar 访问 GM 按 512 字节粒度处理，多核同时访问同一连续 512B 区会被串行处理；用 GetBlockIdx 参与的错位访问或调整切分策略消除冲突。
use_when:
  - 搬运同等数据量时单核带宽明显低于同类 kernel，GM 基址或 tile 起点只保证 32B 对齐
  - 按核连续切分的多核 kernel，所有核在同一轮循环访问相同地址范围
  - 核数加多后耗时没有等比下降，各核访问区间首尾相接
platforms: [950, a2]
exec_model: [simd]
scope: [kernel, cross-core]
tags: [domain/data-movement, domain/tiling, symptom/perf-regression, mechanism/dma-alignment, mechanism/bandwidth-bound, technique/align-tile, api/DataCopy, api/GetBlockIdx, api/SyncAll]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/operator_practice/simd_operator_optimization/memory_access/gm_address_512b_alignment.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p64_gm_address_conflict_avoidance.md
---

# GM 地址按 512B 对齐取带宽，多核同刻访问同一 512B 区会被串行

## 适用条件

- 对齐与带宽的结论出自官方文档的实测对比，适用产品明确列为 Ascend 950PR、950DT 系列与 Atlas A2 系列；多核同一 512B 区串行冲突的机制与错位访问配方记录在 A2。
- 冲突规避只对多核 kernel 有意义，单核算子不适用；对齐判断对 GM 到 UB 和 UB 到 GM 两个方向都成立。

## 要点

**先查对齐。** 搬运同等数据量而单核带宽低于同类 kernel 时，先看 GM 基址和每个 tile 起点的对齐。保证 GM 地址 512B 对齐最能发挥带宽效率，来源是 AI 处理器内部设计约束；官方对比图中，差距最大时 32B 对齐场景只能达到 512B 对齐场景的 70%。文档注明测试数据与处理器型号相关且存在抖动，具体数值不必与文档严格一致，方向性差距可以按此判断。

**再查多核冲突。** MTE2、MTE3、Scalar 访问 GM 按 512 字节粒度处理，多核同时访问连续 512B 范围内的地址会被串行处理。按核连续切分、循环内所有核以相同次序扫过相邻地址范围的 kernel 是高危形态，先核对循环体里有没有 GetBlockIdx 参与访问相位：

```cpp
// 反例：所有核同一轮访问相同地址范围
for (int i = 0; i < loopOneCore; i++) {
    DataCopy(dst, src[i * blockSize], blockSize);
}
// 正例：错位访问，各核起始相位错开
for (int i = 0; i < loopOneCore; i++) {
    int newProgress = (i + GetBlockIdx()) % loopOneCore;
    DataCopy(dst, src[newProgress * blockSize], blockSize);
}
```

**处理手段两类。** 循环内错位访问如上例，host 侧调整切分策略、错开各核地址窗口是另一类。错位后各核同一时刻落在不同的 512B 区；节奏需要全核对齐时配合 SyncAll。定核与循环结构可用固定检索入手：grep GetBlockIdx、GetBlockNum、DataCopy、SyncAll 的出现位置，确认多核并行的访问模式是连续还是错位。

**代价复核。** 错位增加地址计算复杂度，可预计算 offset 表；切分策略变更可能影响其他优化（尾块均衡、L2 命中）；SyncAll 有自身开销，先评估是否必要再加。

## 验证与边界

- 512B 对齐的带宽对比来自官方文档的实测图（GM→UB 与 UB→GM 两方向），适用产品为 950PR、950DT 与 Atlas A2；"70%" 是差距最大时的单点读数，不同数据量下的倍数以实测为准。
- 多核串行冲突的机制描述与错位访问模板来自 A2 上记录的规避方法，来源未给出单例加速倍数；动手改循环前先确认多核冲突是当前瓶颈，避免把串行等待误归因到对齐或切分。
- 错位访问不改变每核处理的数据集合，只改变访问的相对相位，精度口径不变；正例中的取模会改变每轮实际搬的块序，有跨轮状态依赖的循环要先确认无影响。
- 512B 冲突粒度是否随架构变化，来源只覆盖 A2，其他平台沿用前需重测。

## 来源与关联

- 来源：gm_address_512b_alignment.md（`ops/ascendc/guides/operator_practice/simd_operator_optimization/memory_access/`），支持对齐结论、70% 带宽对比与适用产品；p64_gm_address_conflict_avoidance.md（`contrib/ascendc/runbooks/performance/`），支持 512B 粒度串行冲突机制与错位访问模板。
- 950 上 DMA 的最小 32B 粒度及标量短搬运的静默失败见 [950 上 DMA 最小 32B 粒度](../../implementation/data-movement/dma-32b-minimum-granularity.md)。
- SyncAll 等同步自身的开销与双缓冲的取舍见 [双缓冲、搬运与计算重叠、同步降本](../pipeline/pipeline-overlap-sync-cost.md)。
