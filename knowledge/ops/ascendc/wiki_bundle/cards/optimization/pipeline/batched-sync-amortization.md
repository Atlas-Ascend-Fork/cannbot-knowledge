---
title: 逐行跨流水同步太贵：摊到批次边界，批内集中生产、消费、写回
summary: 事件设置、等待和流水排空有与数据量无关的固定成本。相邻迭代彼此独立时，把多个工作单元组成批次：按 UB 容量、队列深度与事件槽位定批大小，批内集中发 MTE2，一次 MTE2_V 同步后连续计算，再一次 V_MTE3 同步集中写回，多批用环形槽位复用缓冲。950 实测 scatter 类 3.8x、归一化锚点 2.62x。
use_when:
  - 循环每行各发一遍 MTE2_V 与 V_MTE3，画像里流水频繁排空
  - 相邻迭代没有数据依赖，但每个单元各自走一遍搬运、同步、计算
  - 单个工作单元占不满 UB，能一次搬入多行再一起算
  - 改成批量后偶现错误或槽位被覆盖，环形槽位复用前不知道要等谁
platforms: [950]
exec_model: [simd]
scope: [kernel]
tags: [domain/synchronization, symptom/perf-regression, mechanism/sync-overhead, mechanism/buffer-reuse, technique/batch-copy, api/SetFlag, api/WaitFlag, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/batched_sync_amortization.md
---

# 逐行跨流水同步太贵：摊到批次边界，批内集中生产、消费、写回

## 适用条件

- 循环内反复执行 MTE2、V、S、MTE3 等跨流水同步，且相邻迭代彼此独立的数据流；做法跨算子类通用。
- 前提：批内工作单元没有必须逐项提交的依赖，可以先集中搬入再集中计算或写回；UB 能同时容纳批内活动数据与必要的环形槽位；批内若更新同一地址，能证明顺序无关或先完成地址去重。
- 不覆盖：工作单元间存在严格生产消费链、顺序敏感副作用、逐项同步本身是可见性契约的数据流；单个工作单元已占满 UB、批大小只能为 1 的场景没有摊销空间。

## 要点

**判别。** 同步次数与工作单元数同阶：每行或每元素各发一遍 SetFlag/WaitFlag，各流水频繁排空。事件设置、等待和排空的固定成本与数据量无关，工作单元越小、这种开销占比越高。相邻迭代彼此独立、允许先集中搬入再集中处理，是可批化的两个信号。

**处理：批级流水。** 实施顺序：

1. 画出单个工作单元的流水依赖图，标出每个 SetFlag/WaitFlag 或 barrier 保护的数据。
2. 选择可独立组合的批次边界，批大小按 UB 容量、队列深度、事件槽位和单次 API 上限共同计算，避免拍常数。
3. 批内集中发射 MTE2，完成一次 MTE2_V 同步后连续执行计算，再经一次 V_MTE3 同步集中写回。
4. 多批之间用环形索引复用槽位，覆盖某个槽位前等待最后一个消费者完成。
5. 尾批单独处理；批大小为 1 时保持与原路径等价。

**回滚信号。** 出现偶发错误、事件死锁、槽位覆盖、UB 超限或批化后流水空洞增大时回退。两类典型失误：过度后移同步导致读取未就绪数据；过早复用环形槽位覆盖仍在消费的数据。批过大会增加 UB 压力和尾部浪费，反而降低并行度。

**验证。** 用 profiler 确认同步次数从逐工作单元下降到逐批次，同时观察各流水空闲比例和 UB 占用；正确性覆盖满批、尾批、批大小为 1、槽位回绕和同址更新场景，并检查跨流水可见性。

## 验证与边界

- 950 上两类算子实测：scatter-update 类单 case 从 4383.0us 降到 1165.0us（3.8 倍，精度 20/20 通过）；归一化多行队列批化锚点从 44.24us 降到 16.863us（2.62 倍，全部通过）。
- 批化改变的是同步的粒度，每个跨流水依赖仍须在批级数据流图中重新证明被覆盖，直接删掉原同步而出具新证明会引入竞争。
- 批大小为 1 且无环形槽位的退化形态应与原路径等价，改完做一次等价性核对再放量。
- 收益倍数只在 950 记录过，其他平台不要外推，先用代表 shape 实测。

## 来源与关联

- 来源：batched_sync_amortization.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持机制、实施步骤、实测倍数与适用边界。
- 双缓冲与同步降本的整体取舍见 [双缓冲、搬运与计算重叠、同步降本](pipeline-overlap-sync-cost.md)。
- 事件按生产者到消费者方向配对见 [事件方向与生产者消费者](../../implementation/sync-and-pipeline/event-direction-producer-consumer.md)。
- SetFlag/WaitFlag 跨迭代配平与空分支发布规则见 [SetFlag/WaitFlag 逐轮配平](../../debugging/runtime-faults/err-507014-setflag-waitflag-pair.md)。
