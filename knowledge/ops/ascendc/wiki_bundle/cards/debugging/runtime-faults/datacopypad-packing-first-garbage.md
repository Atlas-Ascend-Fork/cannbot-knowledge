---
title: DataCopyPad 的 32B 打包偏移与首 launch 残留 UB：两个单次测试看不见的静默陷阱
summary: 跨 block 完成标志轮询稳定撞满上界但数据早已就绪，先查读回布局：DataCopyPad 搬 4B 块时 UB 侧补齐到 32B 再叠加 dstStride 间隔，标志 i 实际落在 64B 步距上。另一族静默错是首 launch 读到残留 UB，用 device 端 PRINTF 逐段对拍找出只在首次为脏的块并显式初始化；Fill 加屏障只是扰动调度。
use_when:
  - designated block 的轮询每一次都稳定撞满安全上界，kernel 退出后结果完全正确
  - DataCopyPad 的 blockLen 只有 4B 这类小块，判等读的是自己推的偏移
  - 全量必现单元素污染且常在 flat index 0，单独跑该例或换随机数据却通过
  - 同一输入连跑两次，第一次错、第二次与 golden 逐位一致
platforms: [a2, a3]
exec_model: []
scope: [kernel, cross-core]
tags: [domain/data-movement, domain/synchronization, symptom/wrong-result, symptom/nondeterministic, mechanism/dma-alignment, mechanism/uninitialized-memory, technique/printf-dump, technique/probe, api/DataCopyPad, api/DataCacheCleanAndInvalid, tool/printf]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/discovered/disc_x171.md
---

# DataCopyPad 的 32B 打包偏移与首 launch 残留 UB：两个单次测试看不见的静默陷阱

## 适用条件

- 跨 block 完成标志、轮询同步、多 block 协作的 kernel；以及“首 launch 与后续 launch 行为不同”的静默精度问题。
- 来源素材未记录设备型号与 CANN 版本（草案级）；陷阱一的具体偏移数值（32B 打包、64B 步距）来自 blockLen=4B、dstStride=1 这一组合的实测，换 dtype 或 blockLen 后要按同样方法重新核对打包布局。
- 不覆盖跨 launch 的 L0 竞态与 host 读回地址错误。

## 要点

**陷阱一的判据：轮询稳定撞满上界而数据正确，先查读回布局。** designated block 的完成标志轮询每一次都稳定撞满安全上界，但 kernel 退出后数据完全正确（其实早已就绪），且单进程单流单 case 就能稳定复现。满足这个组合时不要先查并发或可见性，先查判等读的偏移。

**陷阱一的真因。** DataCopyPad 搬小元素块时 UB 侧按 32B 对齐打包：实测 `DataCopyPad(blockCount=gg*2, blockLen=4B, srcStride=28B, dstStride=1)` 把每个 4B 块补齐到 32B，再叠加 dstStride 个 32B 间隔，第 i 个标志实际落在 64B 步距上，而判等读的是 32B 步距。修法是把整组标志当连续 1D 缓冲一次搬（blockCount=1，长度 n*32B），打包与判等用同一套偏移。任何 DataCopyPad 的小元素块都要先确认 UB 侧打包布局，再写判等索引。

**陷阱一的两条误诊路径（都试过，都不是主因）。** 怀疑并发 case 串改标志：改成 per-forward 标志区加 epoch 后现象不变。怀疑 MTE3 写 GM 后另一 block 的 MTE2 读不可见：加 dcci 后现象仍不变。两者都是被“看起来像同步问题”带偏的。

**可见性按访问方式区分。** 只有 Scalar 经核内 DCache 访问 GM 时才需要 DataCacheCleanAndInvalid；DMA 路径（MTE3 写、MTE2 与 DataCopyPad 读）用完成与顺序同步（SetFlag/WaitFlag、SyncAll）。刷新 DCache 不能替代 DMA 完成顺序，更不能用它掩盖布局错误。

**陷阱二的指纹：同一输入连跑两次，第一次错、第二次逐位一致。** 全量下必现单元素污染（其余元素逐位一致、污染常在 flat index 0），单独跑该例或用随机数据跑多次却通过。连跑两次的对比提示首 launch 读到了未初始化或残留 UB；工作区初始化时序等问题也可能呈现同样现象，不能仅凭该现象定论，要进入下面的定位步骤。

**陷阱二的无效与有效路径。** 对目的缓冲 Fill(0)、Fill(非零常量)、Fill 加 PipeBarrier<PIPE_V> 都只扰动调度：子集能过、全量仍败，不要拿子集通过当修复证据。有效路径是 device 端 PRINTF 对拍，按升宽 Cast、广播、RA 归约、写回四处逐段输出，找出“只在首 launch 为脏”的那块 UB，显式初始化它。修复后同时验证单跑、连跑、全量三种口径。

## 验证与边界

- 陷阱一的打包偏移来自一次实测（blockLen=4B、dstStride=1 的参数组合）；blockLen 与 dstStride 变化后打包结果要重新确认，“稳定撞满上界而数据正确”的判据与排查方法不依赖具体数值。
- 陷阱二的“连跑两次”只是分类线索，它不是唯一根因；PRINTF 逐段定位是有效的定位路径，本卡未附逐段数据。
- 两个陷阱在 a2、a3 标签下记录，具体平台与版本未注明；跨平台引用前先在目标平台构造同款最小复现。

## 来源与关联

- 来源：disc_x171.md（`contrib/ascendc/optimizations/evolution_strategies/discovered/`），支持两个陷阱的现象、误诊路径与修法。
- 同族“单次测试看不见的静默错误”见 [跨 launch L0B 竞态](err-507015-l0b-launch-race.md)。
- DCache 与 GM 一致性的机制背景见 [内存一致性与缓存刷新](../../implementation/sync-and-pipeline/memory-consistency-cache-flush.md)。
- 读起来像同步的空操作见 [伪同步两例](fake-sync-noop-barrier.md)。
