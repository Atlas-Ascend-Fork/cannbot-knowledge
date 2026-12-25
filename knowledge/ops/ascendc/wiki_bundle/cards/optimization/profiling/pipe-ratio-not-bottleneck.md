---
title: 流水占比高不代表瓶颈：发射开销与带宽受限的判别探针
summary: op_summary 的 vec/scalar/mte 占比是可重叠的流水 cycle 份额，只能定排查顺序，不能当瓶颈结论。MTE2 占比 0.78 仍可能是逐条描述符的发射开销。先用每描述符耗时或搬运量探针（只改字节数、不改发射数）判定：耗时正比字节数是带宽受限，几乎不变是发射受限，两个方向的处理手段相反。
use_when:
  - op_summary 里 aiv_mte2_ratio 0.7 以上，想直接下带宽饱和的结论
  - memory_bound 接近 1 但 mte_ratio 不高，vec 加 scalar 合计过半而 mac_ratio 很低
  - 想用字节数除以时间反推所需带宽，结果高得离谱，据此判断已到物理下界
  - 融合后的单 kernel 反而比非融合的多 kernel 链还慢
platforms: [310p, 950]
exec_model: []
scope: [kernel]
tags: [domain/profiling, domain/compute-vector, symptom/perf-regression, mechanism/bandwidth-bound, mechanism/instruction-throughput, technique/probe, technique/ab-compare, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/msprof_pipe_ratio_bound_classification.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/mte2_issue_overhead_vs_bandwidth_bound.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/fa_950/probe_issue_bound_vs_bandwidth_bound.md
---

# 流水占比高不代表瓶颈：发射开销与带宽受限的判别探针

## 适用条件

- 结果正确但按直觉优化没有收益，或优化方向不明时，用 msprof op_summary 的流水占比先定排查方向，再用本卡的探针判别瓶颈类型。读 op_summary 列（`vec_ratio`、`scalar_ratio`、`mac_ratio`、`mte2_ratio`、`memory_bound`，950 上是 `aiv_*_ratio`）的场景适用。
- 310P（dav-m200）加 CANN 9.1.0、Ascend 950PR 加 CANN 9.2.0 上实测过占比读法与判别链；搬运量探针在 Ascend 950（950DT）的 SparseFlashAttention 上验证。其他平台的 op_summary 列名与占比基线不同，判别阈值要重新标定。
- 不覆盖 mac_ratio 已经很高、Cube 吃满的场景，那个方向按 tiling 与尾块排查。只有端到端时延、没有 op_summary 数据时做不了这里的判别。

## 要点

**占比只给排查顺序。** 各流水占比是可重叠的 cycle 份额，不能相加当互斥的墙钟时间，也不能仅凭占比排除访存或同步限制。采集命令按平台：

```bash
msprof --ai-core=on --task-time=on ./<app>        # 310P：读 *_ratio 与 memory_bound
msprof --aic-metrics=PipeUtilization ./<app>      # 950：读 aiv_*_ratio
```

kernel 级数据在 `op_summary_*.csv`，按 `Task Duration(us)` 取中位行。`task_time_*.csv` 常只有 PLACE_HOLDER_SQE 或 N/A 行，不要从它找 kernel 级数据。

| 占比形态 | 优先方向 |
| --- | --- |
| vec_ratio + scalar_ratio 明显高于 mte2_ratio，mac_ratio < 5% | 向量/标量指令条数与组织：数源码里的逐行 V 调用与标量循环 |
| mte2_ratio 最高且 memory_bound 接近 1，vec/mac 都低 | 搬运（先按下一节再分一步） |
| mac_ratio 高但利用率低 | tiling 与尾块 |

310P 一例实测 `vec_ratio` 0.432、`scalar_ratio` 0.318、`mte2_ratio` 0.347、`mac_ratio` 0.021、`memory_bound` 0.803。memory_bound 0.8 很像搬运瓶颈，实际 vec 加 scalar 合计过半，主导成本是逐行 V 调用与标量循环；把 memory_bound 直接当搬运瓶颈结论是误判。`scalar_ratio` 高只提示可能有逐行标量循环（逐行 `GetValue`、按下标的 `Muls`/`Duplicate`），占比区分不了标量计算与标量等待，要回源码确认。`cube_utilization` 低也不一定是 tiling 问题，可能只是立方没被用上。样本可疑时用 `aiv_total_cycles` 按核数与额定频率折算，与 `aiv_time` 对账自洽，可排除频率读错与样本错位。

**MTE 占比高再分一步：发射开销还是带宽受限。** 950 上实测一个反例：融合单 kernel 比非融合的五 kernel 链还慢约 2.43x，MTE2 ratio 中位 0.776 绝对主导，看似带宽跑不动；基线的搬运形态是逐行小 DMA，每行 256B 一条 NdDma 描述符，每核 128 条 MTE2 描述符。判别步骤：

1. 从代码静态数出每核的 MTE2 描述符条数，代码改动后重数。
2. 每描述符耗时 = MTE2 泳道时间 ÷ 描述符条数。本例比 256B 在 GB/s 级带宽下的传输时间高一个量级以上。
3. 泳道时间折算单核与聚合有效带宽，与平台带宽能力对照。本例低 1 到 2 个数量级。

每描述符耗时远大于单条数据的传输时间，就是发射/描述符开销 bound：时间花在描述符发射与装配上。杠杆是合并搬运（每核 128 条压到 4 条以内，单条 4 到 8KiB 连续块）、不变量常驻（被重复搬入的数据一次载入 UB）、消除重复读；减数据量在这里无效，本例 unique 流量只有 576KiB，减流量空间本来就小。

**更直接的探针：只改字节数，不改发射数。** 把可疑搬运循环里每条 DataCopy 的长度乘 2 或除以 2，循环结构、迭代次数、地址计算、同步逐字不动，看耗时趋势（T 为基线耗时）：

| len/2 耗时 | len*2 耗时 | 结论与动作 |
| --- | --- | --- |
| 约 0.5T | 约 2T | 带宽受限：减数据量（去重、复用、压缩），减发射次数无效 |
| 约 0.8T | 约 1.3T | 混合，偏带宽 |
| 约 T | 约 T | 发射受限：减发射次数、每次多搬、摊薄依赖链，减数据量无效 |
| 大于 T | 约 T | 发射受限，且当前粒度已在效率拐点，别再调小 |

950 实测锚点（SparseFlashAttention）：搬运量翻倍耗时仅 +2%，减半反而慢 6%，发射受限、带宽有一倍以上余量。这条结论推翻了此前"搬 4.3GB 只用 795µs 需要 5.4TB/s，物理上不可能，已到下界"的推算；字节数除以时间的反推必须先验证"时间正比于字节数"，这个前提可能为假。

**探针纪律。** 三个点（len/2、len、len*2）都测，看趋势不看单点，每点重复 3 次以上，取样间隔足够长；探针故意算错，精度必然失败，只看耗时，不要去查精度问题；翻倍可能读越界，目的行距不够时改用减半加一个更小的第三点定趋势；测前备份基线文件，测完立即回退，diff 确认无探针残留，回退后复测确认性能恢复。

**发射受限确认后的连带结论。** 每次发射多搬几乎免费，可重新评估此前因搬运量放大而否掉的方案；减少发射次数是唯一有效杠杆，不再优化字节数；此前所有"乘带宽"的定量结论作废；同一循环里 scalar 与 mte2 同时高占比是同一条发射链的两面，不当成两个独立瓶颈分别优化。"多搬几乎免费"不等于"合批一定划算"，合批若需要取索引并集，并集膨胀会同时放大算力与容量代价，其余约束要各自核算。

## 验证与边界

- 310P 加 CANN 9.1.0 实测：占比形态如上；按占比选型（批量化代替逐行调用）重写后合并收益约 1.4x，未做逐手段消融，不能拆归因到单一手段。
- Ascend 950PR 加 CANN 9.2.0 实测：MTE2 0.776 的判别链一次到位，折算有效带宽距平台能力低 1 到 2 个数量级；同一 kernel 的另一轮采集 scalar 占比 0.51 与 0.333 有出入，MTE2 主导的结论一致但幅度未跨轮复现。
- 搬运量探针在 950（950DT）SparseFlashAttention 上实测：128B、256B、512B 三点，翻倍 +2%、减半 +6%；数值绑该 kernel 形态，其他 kernel 要重测三点。
- 每描述符判别依赖静态数出的描述符计数与泳道时间，两者都要随代码改动重取。
- 探针要求只改 len 一个量，循环结构同变时无法归因。
- 占比不设跨算子阈值：不主张 vec 加 scalar 大于 mte 即指令数瓶颈，也没有"scalar_ratio 超过某值即存在标量循环"的判据。
- 910 系平台的 op_summary 列名与占比基线不同，未验证，判别阈值需重标。

## 来源与关联

- 来源：msprof_pipe_ratio_bound_classification.md（`ops/ascendc/runbooks/performance/`），支持占比只定排查顺序与 310P 实测形态；mte2_issue_overhead_vs_bandwidth_bound.md（同目录），支持每描述符耗时与有效带宽判别及 2.43x 反例；probe_issue_bound_vs_bandwidth_bound.md（`ops/ascendc/optimizations/ascendc_performance_strategy/fa_950/`），支持搬运量探针设计、判读表与实测锚点。
- 计时口径（aclrtEvent 只计 kernel、去首跑取中位数）见[计时口径：aclrtEvent 只计 kernel、去首跑取中位数](kernel-only-median-timing.md)。
- 带宽指标的口径与假象见[带宽口径：利用率字段差十倍、L2 工作集假象](bandwidth-metrics-caliber.md)。
- 确认带宽受限后优化计算链没有收益的另一面见[带宽受限的 kernel 优化计算链没有收益](bandwidth-bound-compute-nogain.md)。
