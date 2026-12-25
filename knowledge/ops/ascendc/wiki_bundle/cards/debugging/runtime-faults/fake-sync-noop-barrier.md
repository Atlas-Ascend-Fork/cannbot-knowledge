---
title: 伪同步两例：DataCacheCleanAndInvalid 不是 GM fence，PIPE_V 屏障在 arch35 为空
summary: arch35（950）上两个读起来像同步的空操作：DataCacheCleanAndInvalid 展开为一条非阻塞的 PIPE_S dcci 指令，只管标量单元的 DCache，排不了 Fixpipe 写 GM 到 MTE2 读 GM 这类 DMA 通路上的顺序问题；PipeBarrier<PIPE_V> 被 if constexpr 吞掉，不发射指令也不报错。涉及向量管线的排序用 SetFlag/WaitFlag，全排空用 PIPE_ALL。
use_when:
  - cube Fixpipe 写 GM 的结果由消费者 MTE2 DataCopy 读，插了 DataCacheCleanAndInvalid 仍见竞态
  - 想给 GM 中转的 Cube 到 Vector 握手找一个 GM 数据可见性 fence，公开接口里只看到 dcci
  - arch35 上 PipeBarrier<PIPE_V>() 写在代码里像同步点，编译零告警，运行却出竞态
  - 标量读写 GM 与其他核的修改之间想刷缓存
platforms: [950]
exec_model: []
scope: [kernel]
tags: [domain/synchronization, symptom/nondeterministic, mechanism/pipe-dependency, mechanism/api-difference, technique/explicit-sync, api/DataCacheCleanAndInvalid, api/PipeBarrier, api/DataSyncBarrier, api/SetFlag, api/WaitFlag]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/datacachecleanandinvalid_scalar_cache_flush_not_gm_fence.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/pipebarrier_pipe_v_compiles_to_nothing_arch3510.md
---

# 伪同步两例：DataCacheCleanAndInvalid 不是 GM fence，PIPE_V 屏障在 arch35 为空

## 适用条件

- Ascend950（arch3510）、CANN 9.1.0。两条结论都来自对 CANN 随包公开头文件的判读（kernel_operator_cache_intf.h、kernel_reg.h、kernel_operator_block_sync_intf_impl.h）加一次 host 侧预处理探针，没有设备运行验证；由头文件事实推出的“因此无效”一步在正文单独标明。
- 不覆盖 2201（a2/a3）平台上这两个原语的行为；220x 上的设备负结果单独说明，不能直接搬到 arch35。

## 要点

**DataCacheCleanAndInvalid 是标量缓存刷新，管不了 DMA 通路顺序。** arch35 上常用的双参 GlobalTensor 形式（无 DcciDst 参数）展开链终于一条 dcci 内建指令：一条指令、无屏障、无流水同步、无等待，流水类型是 PIPE_S。厂商文档说明它处理的是标量单元 per-core Data Cache 与 GM 的一致性（读其他核可能改过的 GM 数据、把标量 GM 写立即刷出）；DMA 单元对 GM 的读写（UB 与 GM 之间的搬运路径）没有 Cache 一致性问题。Cube Fixpipe 写 GM 与消费者 MTE2 读 GM 都是 DMA 路径访问，不经过这条缓存，所以它排不了这个顺序问题。这一步推断未上板验证。

**标量 hazard 才用它。** 框架自己的跨核 GM 消息（matmul server）用的是带显式目的的三参形式 `DataCacheCleanAndInvalid<int64_t, CacheLine::SINGLE_CACHE_LINE, DcciDst::CACHELINE_OUT>(msgGlobal)`，消息是标量写的 GM 数据，正是该接口的目标 hazard。标量经核内 DCache 访问 GM 的场景才需要它；DMA 路径的完成顺序要用事件同步。

**CANN 另有一个形状不同的原语，别当成已验证的答案。** DataSyncBarrier<MemDsbT>（展开为 dsb）的文档语义是“阻塞后续指令执行，直到所有之前的内存访问指令执行结束”，MemDsbT 含 ALL/DDR/UB/SEQ，DSB_DDR 等待 GM 访问。它的编译门控包含 3510 在内的八个架构值，并非 arch35 专属，厂商支持表覆盖 A3、A2、950PR/950DT。dsb 能否修复上述竞态没有上板验证。220x 上的记录是负面的：dcci 单独作为确定性缓解被实测否定（生产侧、消费侧、cube 输出三处 DataCacheCleanAndInvalid 都试过无效），dcci 加 dsb 加 GM 槽位的完整配方在循环双向握手中挂死。arch35 上 cube 到 GM 再到 vector 的排序语义至今没有已证实的 fence 结论。

**PipeBarrier<PIPE_V> 在 arch35 分支编译为空。** kernel_reg.h 的 arch35（3510/5102）分支结尾是 `if constexpr (pipe != PIPE_V) { pipe_barrier(pipe); }`，所以 `PipeBarrier<PIPE_V>()` 不发射任何指令：无编译错误、无运行告警、源码里看起来是同步点。同函数里两个邻居做对比：PIPE_S 是响亮的 static_assert，会编译失败；PIPE_MTE3 仅在 AIC 半边被省略，向量半边是真实屏障；PIPE_V 是唯一在两半都静默消失的。根因是 pipe_barrier 在 AIV 上的合法范围为 [4,6]，而 PIPE_V 枚举值是 1，头文件在吸收一个非法请求，不是优化。

**替代写法。** arch35 上不要用 PipeBarrier 给任何涉及向量管线的依赖排序：核内涉及 V 的依赖用 SetFlag/WaitFlag<HardEvent::…>，可接受全排空时用 PipeBarrier<PIPE_ALL>。

## 验证与边界

- dcci 展开链、PIPE_S 流水类型、DataSyncBarrier 的门控架构列表、PipeBarrierImpl 的 if constexpr 是头文件判读事实；“dcci 排不了 Fixpipe 到 GM 到 MTE2 的顺序问题”是推断，没有设备验证。
- 220x 的负结果（dcci 单独无效、dcci 加 dsb 配方挂死）不能外推为 arch35 的结论，方向上对该配方的乐观预期不利。
- PipeBarrier<PIPE_V> 空操作的结论绑定 3510/5102 分支；其他架构该调用是否合法以各自头文件为准。
- CANN 升级后先重查 kernel_reg.h 的分支与 dcci 展开链，头文件行为可能变化。

## 来源与关联

- 来源：datacachecleanandinvalid_scalar_cache_flush_not_gm_fence.md（`ops/ascendc/runbooks/runtime/`），支持 dcci 展开链、目标 hazard 与 DataSyncBarrier 的边界。
- 来源：pipebarrier_pipe_v_compiles_to_nothing_arch3510.md（同目录），支持 PIPE_V 空操作与替代写法。
- 何时 Clean/Invalid、代码顺序与可见顺序的机制背景见 [内存一致性与缓存刷新](../../implementation/sync-and-pipeline/memory-consistency-cache-flush.md)。
- 哪些跨流水依赖被自动覆盖见 [自动与手动同步的边界](../../implementation/sync-and-pipeline/auto-vs-manual-sync-decision.md)。
- 标量 DCache 刷新的实际使用场景见 [DataCopyPad 打包偏移与首 launch 残留](datacopypad-packing-first-garbage.md)。
