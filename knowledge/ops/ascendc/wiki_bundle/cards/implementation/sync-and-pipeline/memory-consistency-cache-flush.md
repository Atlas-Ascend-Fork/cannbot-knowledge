---
title: 代码顺序不等于可见顺序：DCache 副本用 DCCI 清，执行顺序用同步原语建
summary: 跨流水、跨核或 Host-Device 传数据时结果偶发错误，或加了同步仍读到旧值。NPU 是弱一致性模型，Scalar 写 GM 先停留在核内 DCache 的 Dirty 行，同步原语只建立顺序、不清缓存副本。处理按三件分工：DCCI 管副本写回与失效，DSB 等访问完成，同步原语建执行顺序，三者不能互相替代。
use_when:
  - 加了 SetFlag/WaitFlag 或核间同步，Scalar 读 GM 仍拿到旧值
  - 同一 GM 地址混用 DCache 普通读写与原子操作或绕缓存写
  - 多核写同一条 64B Cache Line 内的不同字段，写回后互相覆盖
  - 多核累加同一 GM 地址结果偏小，各核的普通写互相覆盖
platforms: [950, a2]
exec_model: [simd, simt]
scope: [kernel, cross-core]
tags: [domain/synchronization, domain/memory-layout, mechanism/pipe-dependency, mechanism/cache-reuse, mechanism/address-space, technique/explicit-sync, api/asc_dcci_single, api/asc_sync_data_barrier, api/asc_sync_notify, api/ReadGmBypassDCache]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/programming_guide/advanced_programming/memory_model/memory_consistency.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/programming_guide/advanced_programming/memory_model/cache_coherence.md
---

# 代码顺序不等于可见顺序：DCache 副本用 DCCI 清，执行顺序用同步原语建

## 适用条件

- SIMD kernel 里跨流水、跨 AI Core 或 Host 与 Device 之间通过 GM、UB 传递数据，需要建立可预期的读写顺序，并且访问路径涉及 DCache 副本时使用本卡。Cache Line 大小、Cache 容量等硬件事实按 NPU 架构 3510（950）与 2201（A2）的官方表格给出。
- 结论来自官方编程指南的内存一致性与缓存一致性文档，属于机制与接口约束层面的归纳，没有上板实测；接口在各产品的支持范围以对应版本文档为准。
- 不覆盖 UB 内部队列框架的同步（由 TQue 生命周期处理），不覆盖 SIMT 块内共享 UB 的同步协议细节（见关联卡），也不覆盖核间 flag id 与 pipe 的选择规则。

## 要点

**先分清两类问题，处理手段完全不同。** 结果偶发错误时，先判断是副本问题还是顺序问题，再对症下药。

| 类型 | 关注点 | 典型现象 | 处理手段 |
| --- | --- | --- | --- |
| 缓存一致性 | Cache 副本与下一级存储的值是否一致 | DCache 保留旧值，或 Dirty 副本未写回 GM | DCCI |
| 内存一致性 | 多个读写的先后是否符合程序预期 | 看到 flag 置位后仍读不到 data | 同步原语、DSB |

两类问题经常同时出现：只做同步不清副本仍读旧值，只清副本不建顺序仍可能过早读。

**DCache 的基本行为决定了"写已执行"不等于"GM 已改写"。** Scalar 普通读写 GM 经过本核 DCache（3510 上 AIC/AIV 各 32KB，Cache Line 64B；2201 上容量略小）：读会把整条 Cache Line 缓存进 DCache，后续同 Line 读取不再访问 GM；写只修改 DCache 中的行并标记 Dirty，不会立刻写回 GM，要等 DCCI Clean 或该行被替换时才落 GM。SIMT DCache 是直写策略：SIMT 写 GM 同时写到 GM，不形成需要 Clean 的 Dirty 副本，但本核读路径的旧副本问题仍然存在。

**三件分工，任何一件不等于另外两件。** DCCI 处理副本写回与失效；DSB 等待前序内存访问完成；`asc_sync_notify`/`asc_sync_wait`、核间 arrive/wait 建立执行顺序。DSB 与流水同步不写回也不失效副本，DCCI 也不阻塞执行。

**何时 Clean，何时 Invalid。** 判断依据是生产者与消费者各自的访问路径。

| 场景 | 处理 |
| --- | --- |
| Scalar 经 DCache 写 GM，交给其他核或其他路径读 | 写端 `asc_dcci_single`（Clean 写回）加 `asc_sync_data_barrier` 等写回完成，再用同步原语发布 |
| 本核此前缓存过同一地址，之后要读最新值 | 读端先 DCCI 失效旧副本，再读 |
| 前后访问同一 GM 地址且都走同核 DCache | 硬件保证程序序，不需要额外同步 |
| 全程绕缓存 | 用 `ReadGmBypassDCache`/`WriteGmBypassDCache`，或按路径补 DCCI |

核间生产者-消费者的完整发布序列：写 data，DCCI 写端，DSB，核间 arrive/wait；消费侧等待通知后，若本核可能持有旧副本再 DCCI 读端，然后读。任何一侧省略都可能复现旧值。

**混用访问路径有覆盖陷阱。** 同一 GM 地址混用 DCache 路径与绕缓存路径时，硬件不自动维护顺序与副本：DCache 写留下的 Dirty 副本如果晚于绕缓存写写回，会把 GM 恢复成旧值，所以绕缓存写之前先 Clean 加 DSB；原子操作（如 `asc_atomic_add`）绕过 DCache 直接改 GM，普通写在前时原子会从 GM 旧值累加，原子在后读普通值时先失效旧副本。

**多核写同一条 Cache Line 会互相覆盖。** DCache 按 Cache Line 粒度写回，两个核各改同一条 64B 行内的不同字段，写回整条行时后写的核会恢复自己副本里的旧字段。让不同核操作的地址至少相隔一个 Cache Line，或改用绕缓存读写。

**原子操作不建立顺序。** 原子只保证同地址读改写不可分割；两个原子操作之间的先后要求仍要用核间同步建立，否则结果不固定。

## 验证与边界

- 全部结论来自官方文档（memory_consistency.md、cache_coherence.md），没有本仓上板实测；Cache 单元容量与 Cache Line 大小按 3510 与 2201 的文档表格，其他架构先核对再用。
- Scalar 原子操作与 SIMT DCache 是 3510 新增能力；2201 的 Cache 表没有这两项。
- 硬件只维护同核 Scalar 经 DCache 访问同一地址的程序序；跨流水、跨核、跨路径的一致性全部由软件维护，这是文档明确写出的边界。
- L2 Cache 与 GM 之间由硬件保证一致，多核 L2 副本不一致不需要用户处理；L2 预取可能取到尚未写回的旧值，仍要回到写端 Clean 与读端 Invalid 处理。
- DCCI 发出后要用 DSB 等完成再继续。950 上另有两条实测边界：`DataCacheCleanAndInvalid` 不构成 GM fence，`PipeBarrier<PIPE_V>` 在该架构编译为空操作，见关联卡。

## 来源与关联

- 来源：memory_consistency.md（`ops/ascendc/guides/programming_guide/advanced_programming/memory_model/`），支持弱一致性模型、流水内与跨流水顺序、核间协议与 Host-Device 同步；cache_coherence.md（同目录），支持 DCache 行为、DCCI 与 DSB 分工、原子混用与 Cache Line 粒度覆盖。
- 950 上"看起来像同步的指令实际不同步"的实测边界见 [DataCacheCleanAndInvalid 不是 GM fence](../../debugging/runtime-faults/fake-sync-noop-barrier.md)。
- 跨流水事件的方向与配对规则见 [HardEvent 生产者消费者方向](event-direction-producer-consumer.md)。
- 标量读 GM 数据的同步栅栏要求见 [标量读 GM 的同步规则](scalar-read-dma-sync.md)。
