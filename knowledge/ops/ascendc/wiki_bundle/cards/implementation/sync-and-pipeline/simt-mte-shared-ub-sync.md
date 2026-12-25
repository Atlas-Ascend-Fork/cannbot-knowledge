---
title: SIMT 写 GM 后 MTE 读：写侧 asc_threadfence 加核间同步，共享 UB 靠块内屏障
summary: SIMT 写与 DMA 读分属不同执行模型，硬件不保证可见性。缺 fence 时 SIMT 写滞留核内 cache，MTE 读到旧值并覆盖已完成的更新，表现为静默丢更新且精度用例不报错。处理是写侧放 asc_threadfence，跨核消费前 SyncAll，再发 MTE 读；SIMT 块内共享 UB 按块内屏障协议处理。
use_when:
  - 同一 kernel 先由 SIMT/VF 写 GM workspace，随后 MTE/DMA 读同一地址
  - 更新静默丢失，精度用例不报错，读回值等于写入前的旧值
  - 加了 SyncAll 结果仍偶发错误，怀疑写没离开核内 cache
  - SIMT 多线程经 UB 交换数据，或参与屏障的线程集合不确定
platforms: [950]
exec_model: [simt]
scope: [kernel, cross-core]
tags: [domain/compute-simt, domain/synchronization, mechanism/pipe-dependency, mechanism/buffer-reuse, technique/explicit-sync, api/asc_threadfence, api/asc_syncthreads, api/SyncAll]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/simt_write_to_mte_read_visibility.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/simt/shared_memory_and_sync_scope.md
---

# SIMT 写 GM 后 MTE 读：写侧 asc_threadfence 加核间同步，共享 UB 靠块内屏障

## 适用条件

- Ascend 950 上以 `__simt_vf__` 编写的 kernel：先由 SIMT/VF 流水产生 GM 写入，随后由 MTE/DMA 读同一工作区；以及 SIMT 块内共享 UB 的可见性与复用判断。
- fence 与核间同步的必要性在 950 的 scatter 场景排障中实测确认：缺 fence 时全部更新丢失，补齐后 20 例精度用例全部通过。共享 UB 的同步作用域与 UB 预算结论来自 SIMT best-practice 文档，未逐条上板复测。
- 不覆盖工作区只由 SIMT 侧消费、没有后续 MTE 读的场景；平台文档明确保证 SIMT 写对 DMA 读立即可见时也不需要本卡流程。核间 flag 的 id 与 pipe 选择规则见关联卡。

## 要点

**判别：找跨执行模型的数据依赖边。** 在同一 kernel 里列出所有 SIMT/VF 写 GM、随后 MTE/DMA 读同址的依赖边。SIMT 写与 DMA 读之间没有内存一致性或排序保证，写结果可能滞留在核内 cache。实测反例：前一阶段的 SIMT 原子写滞留核内 cache，后一阶段的 MTE 读读到过期值并把已完成的更新覆盖回旧值，全部更新丢失（读回值等于写入前旧值），常规精度用例完全暴露不出来。

**处理：fence 加核间同步，缺一不可。**

```cpp
// SIMT 写侧（VF 内）
写 __gm__ 数据;
asc_threadfence();      // 强制写离开核内 cache
// 写完成后，跨核消费前
SyncAll();
// 之后才发起 MTE 读
```

fence 与核间同步的插入位置必须覆盖所有 SIMT 写到 MTE 读的路径，只放在循环末尾不够。同步次数与依赖边数成正比，不要逐更新加 fence；同步位置错误或过度同步会引入额外流水排空，抵消收益。

**共享 UB 的三类依赖，各自要证明的条件不同。**

| 数据交接 | 要证明的条件 |
| --- | --- |
| 同一块内线程经 UB 交换 | 地址有效、生产完成、参与线程及屏障范围匹配 |
| 同一核块连续执行 VF | 调用顺序与相关流水完成语义匹配，后续不提前复用缓冲 |
| 不同核块经 GM workspace 交换 | 发布/等待协议覆盖所有实际参与核，下一期复用不会覆盖未读数据 |

块内线程读写共享 UB 用 `asc_syncthreads` 建立阶段同步：它阻塞当前 Thread Block 内所有线程到达同步点，并保证同步点前的内存操作对块内线程可见。同一线程内访问同一地址时硬件保证程序序，无需同步。

**参与约束。** 源码里两个 VF 调用串行，不代表其他核块已到达同一阶段；跨核同步还涉及调度模式与工作核数量。条件分支或空工作核导致参与者缺席时，等待无法完成。不能把任意位置添加 SyncAll 或照抄单一 SetScheduleMode 示例当通用修复。

**UB 预算把 SIMT 的几块占用都算进去。** 同时存活的 SIMD 缓冲、SIMT 静态与动态共享区、运行保留区及所选缓存配置共享 UB 容量；SIMT DCache 占用可配置在 32KB 到 128KB，由 UB 总大小扣除静态内存、动态内存和预留空间后确定。容量数值随产品与配置变化，不能固定按某一个值预算。采用动态数组或 LocalMemAllocator 时遵守各自分配协议，同一动态区基地址不能交给两个互不知情的分配器。

## 验证与边界

- fence 必要性与修复效果为 950 实测（scatter 场景，精度 20 例全过，构造含高冲突与全覆盖写后读用例验证无更新丢失）；共享 UB 的同步作用域、UB 预算与分配协议结论来自 best-practice 文档，未逐条实测。
- 失效条件：消费方与写方共享一致的原子或缓存语义、或平台文档保证 SIMT 写对 DMA 读立即可见时，无需 fence。
- 加屏障后偶然通过只说明时序变化，需要进一步证明同步范围与缓冲生命周期正确；验证应覆盖单块与多块、完整与尾数据、多个连续调用及不同缓存配置。
- 过度同步的回退信号：同步开销随更新数线性增长时，重构可见性边界而不是继续加 fence。

## 来源与关联

- 来源：simt_write_to_mte_read_visibility.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持 fence 加核间同步的必要性、插入位置与验证方式；shared_memory_and_sync_scope.md（`ops/ascendc/guides/simt/`），支持三类依赖表、参与约束与 UB 预算。
- SyncAll 参与者缺席导致挂死见 [SyncAll 参与约束](../../debugging/runtime-faults/err-507035-syncall-deadlock.md)。
- 跨核 flag 的身份空间与 pipe 默认值见 [跨核 flag 与 pipe 陷阱](../../debugging/runtime-faults/cross-core-flag-pipe.md)。
