---
title: HardEvent 按真实的生产者到消费者方向选：各引擎配对表与常见方向混淆
summary: 同步边由数据的真实生产流向确定：MTE2_V 是搬入后向量可读，V_MTE3 是算完可搬出，MTE3_V、V_MTE2 是搬出或读完后缓冲可复用。把 MTE3 系事件当成加载完成来用是方向反了，先 Set 后 Wait 跨方向凑对也不是完整配对。事件按阶段分配、编译期定 id、循环收尾排空。
use_when:
  - 写 SetFlag、WaitFlag 时拿不准该用 MTE2_V 还是 MTE3_V
  - 搬出完成和加载完成两种语义用了同一个事件名
  - SetFlag 用一个方向、WaitFlag 用另一个方向，配对凑不到一起
  - 循环结束后输出偶尔没写完，怀疑最后一轮同步缺失
platforms: [agnostic]
exec_model: []
scope: [kernel]
tags: [domain/synchronization, symptom/hang, mechanism/pipe-dependency, mechanism/event-counting, technique/explicit-sync, api/SetFlag, api/WaitFlag, api/HardEvent, api/SyncAll, api/PipeBarrier]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/synchronization/vector_pipeline_event_direction_and_read_placement.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p28_hardevent_producer_consumer.md
---

# HardEvent 按真实的生产者到消费者方向选：各引擎配对表与常见方向混淆

## 适用条件

- 单核内跨流水交接的同步：MTE2、Vector、MTE3、MTE1、Matrix、Fixpipe 各引擎之间用 SetFlag、WaitFlag 建序的场景。
- 方向语义按引擎流水机制成立，与平台无关；使用规则（id 分配、配平、收尾）来自标注 a2 的 playbook，Vector 流水的方向纠错来自指南级素材。事件类型的集合随架构变化，写代码前按所用版本与平台的头文件核对可用枚举。
- 不覆盖跨核同步（SyncAll 与跨核 flag 有单独的卡），不覆盖事件 id 池耗尽的排障，也不覆盖 TQue 队列自带的隐式同步。

## 要点

**先写清数据从哪到哪，再查表选事件。** 事件名的两侧就是生产者引擎和消费者引擎：

| 事件 | 语义 |
| --- | --- |
| MTE2_V | GM 到 UB 搬入完成，向量可读 |
| V_MTE3 | 向量计算完成，可搬出 |
| MTE3_V | 搬出已消费 UB，向量可复用该区 |
| V_MTE2 | 向量已读完输入，MTE2 可覆盖 |
| MTE3_MTE2 | 约束搬出后的同缓冲复用或后继搬运，含义是搬出侧约束 MTE2 侧 |
| V_S / S_V | 向量结果供标量读 / 标量产出后向量消费，两个方向各自成对 |
| MTE2_MTE1 | GM 直搬 L0A/L0B 完成 |
| MTE1_M | L0A/L0B 填完，Matmul 开始 |
| M_FIX | Matmul 结果从 L0C 经 Fixpipe 搬出 |

两个高频误读：MTE3_V 与 MTE3_MTE2 描述的是搬出之后的缓冲复用约束，把 MTE3 系事件解释成加载完成供向量计算，方向就反了；V_S 必须放在实际读取（GetValue、GetAccVal）之前，按外层函数名推断同步位置会漏。

**配对规则。** 每个方向各自成对：SetFlag 与 WaitFlag 用同一个 HardEvent 类型、同一个事件 id，先 Set 后 Wait。先 Set 一个方向再 Wait 另一个方向不是完整配对，两个方向各有自己的 Set、Wait 和事件身份，DMA 也要落在正确的发布之间。PipeBarrier 只在它声明的流水范围内建序，不能当作同步所有流水的替代品。

**事件 id 按阶段分配，不按缓冲分配。** 事件 id 是编译期常量，容量有限（0 到 15 的编译期取值范围，实际配额按架构与类型核对）。双缓冲有两套缓冲也只有一套事件：按阶段转换（搬入完成、计算完成、搬出完成）各占一个 id，同一 id 跨轮复用。约束：同一 id 不能同时服务两组独立同步；SetFlag 在分支内时 WaitFlag 也要在同样的分支条件下，否则永远等不到信号；循环结束后 Wait 所有未完成的 SetFlag，否则最后一轮的搬出可能没写完 kernel 就退出。数据流超过 16 个阶段转换时按阶段合并事件或拆 kernel。

**序不等于可见。** SetFlag、WaitFlag 只保证执行顺序；多核写共享 GM 时仍要 SyncAll 或原子操作保证可见性，跨核的握手与事件池另有专门约束。

**三段流水模板。** 搬入、计算、搬出循环的标准闭合：搬入后 Set MTE2_V，计算前 Wait MTE2_V；计算后 Set V_MTE3，搬出前 Wait V_MTE3；搬出后 Set MTE3_V，下一轮搬入前 Wait MTE3_V 防止覆盖上一轮输出；循环外再 Wait 一次 MTE3_V 排空最后一轮。首轮没有可等的事件，用首轮判断跳过。

## 验证与边界

- 三段流水模板与事件 id 使用规则来自 playbook（平台字段 a2），是方案级配方，未附单次实测数字；采用前在目标平台跑最小用例确认配对不挂死。
- 方向语义纠错（MTE3 系的反向误读、V_S 位置、跨方向凑对）来自指南级素材，属写法纠偏，未附平台实测；与架构强相关的部分（可用事件类型集合、配额）换平台必须核对头文件。
- 950 上部分事件类型不存在（如 FIX_V 类），按 950 语义写的显式同步在别的架构可能编译失败，反之亦然。
- 挂死排查沿两条线：Wait 在 Set 之前执行，或同一 id 被两组同步复用；两者都能用 msprof 的死锁检测辅助确认。

## 来源与关联

- 来源：vector_pipeline_event_direction_and_read_placement.md（`ops/ascendc/guides/synchronization/`），支持方向配对表与三类方向混淆的纠错；p28_hardevent_producer_consumer.md（`contrib/ascendc/runbooks/performance/`），支持事件 id 分配规则、三段流水模板与约束清单。
- 事件 id 池耗尽的静默挂死见 [事件 id 池耗尽的静默挂死](../../debugging/runtime-faults/event-id-pool-exhaustion-hang.md)。
- 逐轮配平与条件消费者的发布规则见 [SetFlag/WaitFlag 逐轮配平](../../debugging/runtime-faults/err-507014-setflag-waitflag-pair.md)。
- 950 上缺失事件类型的编译失败见 [arch35 HardEvent 无 FIX_V](../../debugging/compile-errors/hard-event-missing-fix-v.md)。
- TBuf 流水的完整显式事件模板见 [TBuf 流水必须用显式事件建跨管序](manual-tbuf-pipeline-explicit-events.md)。
- kernel 收尾同步与流同步的边界见 [kernel 末尾的 MTE2_S、MTE3_S 同步不可由 stream 同步代替](kernel-exit-sync-before-return.md)。
