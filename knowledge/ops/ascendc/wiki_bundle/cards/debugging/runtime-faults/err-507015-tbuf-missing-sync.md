---
title: TBuf 没有隐式同步：PipeBarrier<PIPE_ALL> 冒充屏障会以 507015 静默崩溃
summary: 用 TBuf<VECCALC> 组织搬入、计算、搬出的流水时，缓冲不自带任何同步。TQue 的 EnQue/DeQue 自带 MTE2_V 与 V_MTE3 屏障，TBuf 必须用 SetFlag/WaitFlag 显式补齐；实测用 PipeBarrier<PIPE_ALL> 顶替会在 2201 架构上触发 507015 静默崩溃。
use_when:
  - 搬入、向量计算、搬出三段用 TBuf<VECCALC> 中转，段与段之间只插了 PipeBarrier<PIPE_ALL>
  - 流同步偶发返回 507015，报错位置与具体指令对不上，换一种屏障或挪动指令顺序都不能消除
  - 把原来的 TQue 队列改写成 TBuf 以便跨迭代复用缓冲或做缓冲别名，改完开始崩
platforms: [a2, a3, 950]
exec_model: [simd]
scope: [kernel]
tags: [domain/synchronization, symptom/device-error, symptom/crash, mechanism/pipe-dependency, technique/explicit-sync, api/TBuf, api/TQue, api/SetFlag, api/WaitFlag, api/PipeBarrier, api/FetchEventID, error/507015]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ol_94_vec_pipeline_sync_tque_vs_tbuf.md
---

# TBuf 没有隐式同步：PipeBarrier<PIPE_ALL> 冒充屏障会以 507015 静默崩溃

## 适用条件

- 三段式向量流水（DataCopy 搬入、向量计算、DataCopy 搬出，逐行或逐 tile 循环）里用 TBuf<VECCALC> 做中转缓冲的场景。TQue 队列自带隐式屏障，不涉及本卡的坑。
- 507015 崩溃在 2201 架构（910B、910_93 一代）上实测确认，显式事件模板同在该架构验证。TBuf 无隐式同步、TQue 有隐式屏障这一契约由 API 语义决定，950 上按机制推断适用，未上板复测。
- 不覆盖 SIMT VF 与 RegBase 的同步写法，也不覆盖 GM 侧的一致性与 cache 维护问题。

## 要点

**先分清两种缓冲的同步契约。** `TQue<VECIN/VECOUT, depth=N>` 的每次 EnQue/DeQue 自带跨流水屏障：搬入侧到计算侧是 MTE2_V，计算侧到搬出侧是 V_MTE3，写代码的人不需要再插任何事件；depth 不小于 2 时队列自动轮转，搬运与计算还能重叠。`TBuf<VECCALC>` 只是裸的 UB 分配，没有任何隐式同步，段间依赖全部要自己补。

**判别。** 507015 的报错位置与出错指令对不上，把屏障换成别的屏障、挪动指令顺序都不消失时，先检查缓冲类型：段间缓冲是 TBuf 而同步只有 PipeBarrier<PIPE_ALL>，这个写法本身就会触发 507015 静默崩溃。PipeBarrier 顶替不了跨流水屏障，它表达不了 MTE2 搬完之后 V 才能读这层依赖。对照下表决定去留：

| 场景 | 用什么 |
| --- | --- |
| 常规搬入、计算、搬出流水 | TQue，坑最少 |
| 缓冲要跨阶段别名复用，或生命周期在多次迭代内还有子循环，固定深度的队列表达不了 | TBuf 加显式事件 |
| 段间已经写了 PipeBarrier<PIPE_ALL> | 换成 SetFlag/WaitFlag，或回到 TQue |

**处理：每个方向一对显式事件。** 事件 id 用 FetchEventID 取一次，搬入到计算用 MTE2_V，计算到搬出用 V_MTE3，SetFlag 标记生产方完成，WaitFlag 让消费方等待：

```cpp
uint16_t evMte2V = GetTPipePtr()->FetchEventID(HardEvent::MTE2_V);
uint16_t evVMte3 = GetTPipePtr()->FetchEventID(HardEvent::V_MTE3);

for (int r = 0; r < numRows; ++r) {
    LocalTensor<T> a = bufA_.Get<T>();
    DataCopyPad(a, gmX_[r * H], cp, padParams);
    SetFlag<HardEvent::MTE2_V>(evMte2V);          // MTE2 搬完
    WaitFlag<HardEvent::MTE2_V>(evMte2V);         // V 等待搬入

    // ... 向量计算 ...

    SetFlag<HardEvent::V_MTE3>(evVMte3);          // V 算完
    WaitFlag<HardEvent::V_MTE3>(evVMte3);         // MTE3 等待计算
    DataCopy(gmOut_[r * H], a, H);
}
```

选型的默认顺序：普通三段流水直接用 TQue；只有缓冲生命周期、别名或子循环复用确实无法用固定深度队列表达时，才换 TBuf 加显式事件，并且把段间所有冒充屏障的 PipeBarrier<PIPE_ALL> 一并换掉，不能只换一处。

## 验证与边界

- PipeBarrier<PIPE_ALL> 顶替屏障触发 507015 来自 2201 架构上的实测；显式事件模板同在该架构确认可用。950（A5）上按机制推断适用，未复测。
- 事件 id 的取法、逐轮 SetFlag/WaitFlag 的配平规则由关联卡展开，本卡只给三段流水最短模板。
- TQue 的隐式屏障只覆盖搬入到计算、计算到搬出两个相邻段；队列表达不了的复杂生命周期才需要本卡的手工路线，能用 TQue 就不要为省一次封装换 TBuf。

## 来源与关联

- 来源：ol_94_vec_pipeline_sync_tque_vs_tbuf.md（`ops/ascendc/optimizations/`），支持两种缓冲的同步契约、2201 上的 507015 实测、显式事件模板与选型对照。
- TBuf 流水的完整 SetFlag/WaitFlag 模板与事件 id 规则见 [TBuf 流水的显式事件模板](../../implementation/sync-and-pipeline/manual-tbuf-pipeline-explicit-events.md)；逐轮配平与条件消费者的发布规则见 [SetFlag/WaitFlag 逐轮配平](err-507014-setflag-waitflag-pair.md)。
- PipeBarrier 在 arch35 上的其他失效形态见 [伪同步两例：DataCacheCleanAndInvalid 不是 GM fence，PIPE_V 屏障在 arch35 为空](fake-sync-noop-barrier.md)。507015 的 plog 初判见 [507035 向量核异常排查](err-507035-plog-triage.md)。
