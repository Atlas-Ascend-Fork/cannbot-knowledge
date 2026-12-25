---
title: 纯中转的 UB 跳数可以删：plain TBuf 加显式事件同步替代 TQue 桥
summary: GM 进 UB 再回 GM 的通路里，中转段只做拷贝、不做任何变换时，它是为凑 TQue 同步拓扑而存在的纯开销。把中转链路的 TQue 换成一个 plain TBuf，写读之间用显式事件同步，三跳两次同步降到两跳。TQue 只为所在管线的自然前驱插同步，同轮内 MTE2 到 MTE3 这类跨管二次依赖拼不出来，这正是桥被造出来的原因。
use_when:
  - 剖析里某段 UB 到 UB 的 DataCopy 占比高，且该段没有任何计算或变换
  - 通路里有一个只为把数据从上一管线的输出桥接到下一管线输入的中转队列
  - 想省掉一跳 UB 内拷贝和一类同步，不清楚同步该怎么补
platforms: [a3]
exec_model: [simd]
scope: [kernel]
tags: [domain/data-movement, domain/synchronization, mechanism/pipe-dependency, mechanism/buffer-reuse, technique/explicit-sync, api/DataCopy, api/TBuf, api/TQue]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/fa_a3/eliminate_relay_pipe_hop_manual_sync.md
---

# 纯中转的 UB 跳数可以删：plain TBuf 加显式事件同步替代 TQue 桥

## 适用条件

- 通路呈 GM 到 UB、UB 中转、再 UB 到 GM 的多段形态，且中间管线段只搬字节：无 Cast、Transpose、Adds、Mul 等任何变换，A 的输出布局与 C 的输入布局一致（同 dtype、同排布、同 stride）。策略出自 A3 平台的融合算子优化集，正文未附逐算子实测数字。
- 中间段存在的唯一理由是 TQue 自动同步覆盖不到首尾两段的直接依赖。真做变换、或需要在中转段改布局的，不在本卡范围内。
- 事件对需要目标平台支持 A 到 C、C 到 A 的合法 HardEvent（如 MTE2_MTE3、MTE3_MTE2、V_MTE3、MTE3_V、MTE2_V、V_MTE2）；平台不支持时保留中间跳。

## 要点

**判别：逐段问这个拷贝改变了什么。** 只做 DataCopy 的 UB 内拷贝、无计算，是纯桥候选；含任何变换则是真实工作，保留。再确认两点：该段仅因同步拓扑而存在（非数据依赖必需），以及删掉后 A 输出与 C 输入布局一致。剖析里该 UB 到 UB 拷贝（常落在 V 管线）占比高、整条通路是纯 relay，是最常见的触发信号；有些桥是为修同步问题而引入的，修完忘了拆。

**改写。** 中转链路上的入队、出队 TQue 换成一个 plain TBuf（A 的写与 C 的读指向同一缓冲），删去 AllocTensor、EnQue、DeQue、FreeTensor，用 Get 直取；补两对显式同步：

```cpp
auto buf = tbuf.Get<T>();
WaitFlag<HardEvent::MTE3_MTE2>(evtWar);  // WAR：上一轮 MTE3 读完才许覆写（单缓冲跨轮）
DataCopy(buf, gm, len);                  // MTE2 写入
SetFlag<HardEvent::MTE2_MTE3>(evtRaw);   // RAW：MTE2 写完，MTE3 才许读
DataCopy(gm, buf, len);                  // MTE3 读出
```

事件 id 在循环外取一次。单缓冲跨轮复用每轮先 WAR 后 RAW；双缓冲两槽交替可去 WAR。效果是三跳两次同步降到两跳，少一跳 UB 内搬运与一类同步。plain TBuf 不提供任何自动同步，所有跨管线依赖必须手工补全，同步事件类型必须与真实管线对一致。

**同步不能漏、不能倒。** 漏加或事件方向写反，读到未完成或被覆写的数据，表现为 NaN 或错值，且常随迭代位置变化。首轮没有上一轮的 C 侧，A 先于 C 自然成立，但须保证 C 不读到未初始化数据。

**只动纯桥链路。** 别的 TQue（真正的计算流水）保留自动同步，不做全局去 TQue 化。本策略与批量化正交：删跳的收益来自少一跳搬运与同步，与是否批量无关，即使逐元素中转也成立，两者可叠加。

## 验证与边界

- 机制与改写模板出自 A3 平台的策略集沉淀，来源未给实测性能数字；收益判据是中转搬运所在管线时间下降、对应 DataCopy 指令数下降（少一跳）、整体不劣化。改后中转搬运没有下降，说明该跳非瓶颈或非纯桥，重新归因。
- 误删含变换的中转段会数值错误；布局不兼容（不同 stride 或排布）时强删会数据错位，都须退回保留中转。
- A 到 C 无可用 HardEvent 时保留中间跳，强删会编译失败或同步无效。
- 删除的中转缓冲容量可回收或转作他用；同一通路有多段独立数据流时各开一个 plain TBuf，同步独立。
- 纯搬运 kernel（整条通路都是拷贝）的桥接约束见[纯搬运 kernel 的桥接](../../implementation/data-movement/pure-copy-vec-bridge.md)；TBuf 流水的显式 SetFlag、WaitFlag 模板与事件 id 规则见 [TBuf 流水必须用显式 SetFlag、WaitFlag 建跨管序](../../implementation/sync-and-pipeline/manual-tbuf-pipeline-explicit-events.md)；哪些依赖由硬件与 TQue 自动覆盖见[跨流水依赖先查三方覆盖](../../implementation/sync-and-pipeline/auto-vs-manual-sync-decision.md)。

## 来源与关联

- 来源：eliminate_relay_pipe_hop_manual_sync.md（`ops/ascendc/optimizations/ascendc_performance_strategy/fa_a3/`），支持纯桥判定、改写模板、同步红线与不适用边界。
