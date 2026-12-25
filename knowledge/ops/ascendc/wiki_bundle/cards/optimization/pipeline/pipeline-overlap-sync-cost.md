---
title: 搬运与计算串行无重叠：双缓冲盖住流水，粗粒度同步按真实依赖降级
summary: 单缓冲下 MTE 搬运与计算串行，画像特征是 pipe busy 求和接近 100% 但没有单一 pipe 打满。双缓冲把本 tile 搬运与上一 tile 计算重叠，理想收益上界约 max(t_copy, t_compute) 除以 (t_copy+t_compute)；同步降本方向把 SyncAll 与 PIPE_ALL 换成按依赖的 PipeBarrier、SetFlag/WaitFlag 或跨核事件，只在有数据依赖处同步。
use_when:
  - 画像里 MTE2 与 VECTOR 各占一半且都不满载，总时长接近搬运加计算之和
  - trace 里 MTE2 段全部在前、VECTOR 段全部在后，没有交替
  - 循环每轮都有 SyncAll 或 PipeBarrier<PIPE_ALL>，Cube 与 Vector 互相等待
  - 双缓冲使能后可用 UB 减半，需要核对 tile 缓存预算
platforms: [a2, a3, 950]
exec_model: [simd, cube]
scope: [kernel, cross-core]
tags: [domain/synchronization, domain/profiling, symptom/perf-regression, mechanism/double-buffer, mechanism/sync-overhead, mechanism/pipe-dependency, technique/explicit-sync, api/SyncAll, api/PipeBarrier, api/SetFlag, api/WaitFlag, api/InitBuffer]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/opstune/mechanisms/pipeline.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p5_pipeline_sync.md
---

# 搬运与计算串行无重叠：双缓冲盖住流水，粗粒度同步按真实依赖降级

## 适用条件

- 双缓冲与重叠机制的判定口径覆盖 A2、A3、950；细粒度同步替代 SyncAll 的配方记录在 A2。覆盖 TQue 标准流水、裸 MTE 事件流水、Cube-Vector 混合与 AIC:AIV 配比四类形态。
- 前提：UB 或 L1 容量装得下双份 tile 缓存，DB 使能时实际可用容量减半，须核对 TilingData 的 buffer 规划；循环内无跨 tile 数据依赖，有依赖先做依赖分析或改滚动窗口。
- 不覆盖：跨核协议本身的改造（在既定协议内选同步方式）；单点计算瓶颈（先判定 bound，流水化优先级让位于消除真实瓶颈）。

## 要点

**判别：串行无重叠指纹。** pipe busy 求和接近 100% 但各 pipe 都不满，总时长近似搬运加计算之和。trace 里 MTE2 段全部在前、VECTOR 段全部在后说明双缓冲未生效，两者交替出现说明流水健康。同步开销可见的形态：循环每轮 SyncAll 或全局 `PipeBarrier<PIPE_ALL>`，Cube 完成后 Vector 闲置等待，不相关的核也被牵住全局等待。

**双缓冲的收益上界。** 把 tile 搬运与上一 tile 计算重叠，理想收益上界约 `max(t_copy, t_compute) / (t_copy + t_compute)`。计算时间短于搬运时间时先加大计算粒度，否则双缓冲只是把搬运瓶颈暴露出来，不会变快。

**分场景实施形态。**

| 场景 | 形态 | 关键点 |
| --- | --- | --- |
| TQue 标准流水 | `InitBuffer(queue, 2, size)` | bufNum=2；EnQue/DeQue 配对；循环内无多余同步 |
| 非 TQue 裸 MTE | ping-pong 两组 UB 加事件 id | prologue 与 drain 段自行论证，验证强度需提高 |
| Cube-Vector 混合 | workspace 份数 2 到 4 | 减少 Cube 与 Vector 互等 |
| AIC:AIV 配比 | 1:1 改 1:2 | Cube 与 Vector 耗时严重不匹配时收益最大 |

各 pipe 利用率都不高、无明显单一瓶颈时，流水化优先于单点优化，按序尝试：PingPong 粒度调优（先保证计算时间不少于搬运时间）、MMAD 到 Fixpipe 用 UnitFlag 同步替代显式 Barrier、减少单次搬运量（边算边搬不积压）、Preload 窗口（当前计算未完成就启动下一批搬入，搬完算没完等于白搬）、指令提早发射、Vec 融合减少重复搬运。

**同步降本：按依赖选同步方式。** 先找出全部 SyncAll 与 PIPE_ALL，分析真实依赖是谁等谁，再替换；无数据依赖的 SyncAll 直接删除：

```cpp
// 改造前：两段计算之间全局等待，不相关的核也被牵住
ComputeMm1(info);
SyncAll();
ComputeVec1(info);
SyncAll();

// 改造后：同核内按 pipe 或事件方向同步
PipeBarrier<PIPE_V>();                        // 仅 Vector pipe 内的顺序
SetFlag<HardEvent::MTE2_V>(eventID);          // V 等待 MTE2 数据就绪
WaitFlag<HardEvent::MTE2_V>(eventID);
SetFlag<HardEvent::V_MTE3>(eventID2);         // MTE3 等待计算完成
WaitFlag<HardEvent::V_MTE3>(eventID2);
CrossCoreSetFlag<mode, PIPE_FIX>(syncC1V1);   // 跨核 Cube 完成后通知 Vector
CrossCoreWaitFlag(syncC1V1);
```

常见失败：只加 PipeBarrier 仍用 PIPE_ALL 等于没改粒度；HardEvent 方向写反（命名是"源流水_目标流水"，MTE2_V 表示 V 等待 MTE2）导致同步失效；漏掉同步点，数据未就绪就计算，表现为精度错误；多个循环复用同一 eventID 引发死锁。

**验证与回滚。** 精度用工程现有全量测试，不自创容差；性能与基线同计时口径、同 warmup 与重复次数。重叠生效的证据是 MTE 与计算重叠比例大于 30%，10% 到 30% 为部分生效，小于 5% 未生效。回滚条件：speedup 低于 1.05 且加采样复测仍在噪声带内；精度任一 case 失败（该轮性能数字不进报告）；tile 改动后触发 device fault 时回滚并缩小改动粒度，用 msSanitizer 定位。

## 验证与边界

- 重叠比例阈值（30%、10% 到 30%、小于 5%）与 1.05 回滚线来自机制判定口径，覆盖 a2、a3、950；单算子的具体倍数以实测为准。
- 裸 MTE ping-pong 流水的 prologue 与 drain 段论证是已知知识缺口，采用时验证强度需高于 TQue 路径。
- 同管道 V 屏障删除在吞吐饱和的管道上没有收益，先判定是延迟停滞还是吞吐饱和；逐点删减规程见关联卡。
- 事件 id 每核有池容量上限，多事件流水注意耗尽后的静默挂死。

## 来源与关联

- 来源：pipeline.md（`ops/ascendc/optimizations/opstune/mechanisms/`），支持串行指纹、双缓冲上界、分场景形态与验证回滚口径；p5_pipeline_sync.md（`contrib/ascendc/optimizations/evolution_strategies/cards/`），支持同步降本的三类替换方式与常见陷阱。
- 队列深度与双缓冲是否真的生效见 [队列深度与双缓冲](../../implementation/sync-and-pipeline/tque-depth-double-buffering.md)。
- 逐点删减冗余同步的规程与反例见 [核内冗余同步的安全删减](safe-redundant-sync-elimination.md)。
- 事件 id 池耗尽的挂死见 [事件 id 池耗尽](../../debugging/runtime-faults/event-id-pool-exhaustion-hang.md)。
- 哪些跨流水依赖由硬件与 TQue 自动覆盖见 [自动同步覆盖边界](../../implementation/sync-and-pipeline/auto-vs-manual-sync-decision.md)。
