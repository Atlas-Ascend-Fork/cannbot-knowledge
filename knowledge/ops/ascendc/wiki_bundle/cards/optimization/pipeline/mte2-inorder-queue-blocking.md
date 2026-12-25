---
title: 同核 MTE2 按序队列：长 gather 前移会挡住下游小载入，小载入应排在前面
summary: MTE2 在同一核内是按序队列，谁在队列里靠前谁先完成。把长 gather 前移到迭代头想提高发射并行度，实测下游 Cube 的小载入晚一整个 gather（约 1.5 微秒）才完成，依赖链整体拉长，受影响分档上涨 5% 到 11%。迭代头先发下游正在等的小载入，长 gather 排后；要提高 gather 并行靠加槽位，不靠重排。
use_when:
  - 搬运前移的改动让全量 certify 耗时从 322.23us 涨到 338.51us
  - msprof 里 aic_mte2 占比不高（如 0.61），重排搬运顺序却让结果变差
  - 迭代头同时要发长 gather 和下游 mma 等着的小载入，先发哪个拿不准
platforms: [a2, a3]
exec_model: [cube, simd]
scope: [kernel]
tags: [domain/data-movement, symptom/perf-regression, mechanism/pipe-dependency, technique/ab-compare, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/failure_patterns/f7_mte2_inorder_hoist_gather_blocks_consumer.md
---

# 同核 MTE2 按序队列：长 gather 前移会挡住下游小载入，小载入应排在前面

## 适用条件

- 同一个核内多条 MTE2 载入竞争发射顺序的 kernel，典型是分页 KV 的 MLA decode：迭代头既要发长 gather（6 段各 18,432B 的 page gather），下游 Cube 又有小载入（2 段各 6,144B 的 P/P_lo）等着开跑 mma。
- 实测来自一次 MLA decode kernel 的改写对照；来源素材标注 a2、a3 平台范围，未注明具体芯片与 CANN 版本，具体百分比在目标平台重新测。
- 不覆盖跨核的 MTE2 行为，不覆盖 MTE3 与 MTE2 之间的顺序问题。

## 要点

**判别：前移之后按负载分档看耗时。** 把长 gather 前移到迭代头、插在下游小载入之前发车后，k_slots=4（hb<=32）的分档用例集体上涨 5% 到 11%，k_slots=3（hb=64）的分档只涨 1.6% 到 2.6%（中性重排）；全量耗时从 322.23us 涨到 338.51us（+5.3%），精度不受影响。上涨沿 k_slots 分档边界分层，排除窗口噪声。同时用 msprof 字段核对瓶颈归因：aic_mte2 只有 0.61，gather 远没到带宽墙（每核可用约 51GB/s），第一管道是 scalar（0.88），重排不会带来带宽收益。

**机制。** MTE2 是同核按序队列：谁在队列里靠前，谁先完成。长 gather 排在下游小载入之前，下游 mma 就要晚一整个 gather（实测约 1.5us）才开跑；下游完成又门控下一迭代的 K 槽信用与就绪信号，整条依赖链被拉长。前移只改变了队列顺序，没有创造并行。

**处理：按同队列在序安排发车顺序。**

1. 迭代头先发下游正在等的载入（P/P_lo 与 V 载入），让 mma 尽早开跑；长 gather 排在其后，即"C2 供数优先"。
2. 要真正提高 gather 的发射并行度，加 K 槽（L1 预算允许时）或降低分块与对齐参数（如 TOK、dim_align），而不是重排已有槽位的先后。
3. 改完按负载分档复测：受影响档回落、其它档不动，才算改对。

## 验证与边界

- 上涨 5% 到 11%、中性档 1.6% 到 2.6%、全量 +5.3%、下游延迟约 1.5us、aic_mte2 0.61 与 scalar 0.88 都来自该次实测；单次观测，未注明芯片与 CANN 版本，换平台换版本先复核。
- 判别依赖用例按负载分档：没有分层对比时，整体均值可能掩盖分档退化。
- 按序队列挡住的是同队列里靠后的载入。下游若不依赖被挡载入（无数据依赖或有别的事件先行），重排是中性的，本次实测的 k_slots=3 档即是如此。
- 迭代内的发射与消费重叠问题见[轻计算 tile 循环里 TQue 预取不重叠](explicit-prefetch-thin-tiles.md)；占比字段高不等于瓶颈的判别见[流水占比高不代表瓶颈](../profiling/pipe-ratio-not-bottleneck.md)。

## 来源与关联

- 来源：f7_mte2_inorder_hoist_gather_blocks_consumer.md（`contrib/ascendc/optimizations/evolution_strategies/failure_patterns/`），失败模式记录，支持按序队列机制、分档实测数字与三条处理方向。
