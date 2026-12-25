---
title: 队列深度与物理缓冲份数是两回事：双缓冲的开关在 InitBuffer，生效要四处核对
summary: TQue 模板第二个参数是队列深度，InitBuffer 的份数参数才是物理缓冲数量，tiling 里的自定义字段框架不会自动消费。tiling 写 2、kernel 硬编码 1 时 UT 全绿而双缓冲从未发生。双缓冲还要求每核至少两个活动 tile 才有重叠可赚，把 tile 放大到填满 UB 会把重叠挤掉，实测小 shape 回归。
use_when:
  - tiling 里 bufNum 等于 2，kernel 里 InitBuffer 却只分配了一份缓冲
  - UT 断言 tiling 字段全过，流水重叠的收益却始终没出现
  - 想把 tile 放大到填满 UB 预算来减少逐 tile 标量工作
  - 把分片多次装载改成单缓冲整块常驻，想省搬运请求数
platforms: [950]
exec_model: [simd]
scope: [kernel, host]
tags: [domain/synchronization, domain/memory-layout, symptom/perf-regression, mechanism/double-buffer, mechanism/ub-capacity, mechanism/event-counting, technique/guard-check, api/InitBuffer, api/TQue, error/507035, error/507015]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/bufnum_not_double_buffer_switch.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/synchronization/double_buffer_template_queue_occupancy_and_event_closure.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/memory/buffer_ownership_and_slot_layout.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/tile_enlarge_double_buffer_overlap_loss.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/fa_950/antipattern_single_buffer_residency_vs_double_buffering.md
---

# 队列深度与物理缓冲份数是两回事：双缓冲的开关在 InitBuffer，生效要四处核对

## 适用条件

- op_host tiling 与 op_kernel 都是自己写的 AscendC 算子，设计或优化目标包含输入队列的双缓冲；含 UT 断言 tiling 字段的回归场景。
- 核心结论在 Ascend950PR、CANN 9.1.0 上经代码核对与探针扫描确认（argmax 算子交付检视；UB 容量探针）；tile 放大与单缓冲常驻的收益边界来自 950 上多算子的策略引擎实测。队列深度机制按平台通用推断，其他代际未复测。
- 不覆盖 TBuf 的手工流水同步（有单独的卡），不覆盖队列误用导致的挂死，也不覆盖 AllocTensor 不释放的队列复用问题。

## 要点

**分清三个东西。** `TQue<QuePosition::VECIN, N>` 的 N 是队列深度，约束连续入队的占用能力；`pipe.InitBuffer(que, num, bytes)` 的 num 是物理缓冲份数，决定 UB 占用与能否轮转；TilingData 里自定义的 bufNum 是普通结构体字段，框架不解释它，kernel 不显式读取就永远是死配置。双缓冲的开关在 kernel 的 InitBuffer，不在 tiling。

**四处核对表。** 把四者放在同一张表里对：tiling 字段值、kernel 常量（如 BUFFER_NUM）、TQue 模板参数、UT 断言值。kernel 不读 tiling 字段时，UT 断言字段值只能证明预算计算符合预期，不能证明运行时行为符合设计；UT 全绿恰好会掩盖这种不一致（950 实例：tiling 按 bufNum=2 算 2 倍输入缓冲预算、UT 断言 bufNum==2 全过，kernel 里 `BUFFER_NUM=1` 硬编码、`TQue<QuePosition::VECIN, 1>`，流水重叠从未发生，ubFactor 反被保守预算压到一半）。修法两个方向选一个：真正启用双缓冲就改 kernel 常量为 2 并重算 UB 预算、重跑 ST 与 UT；暂不启用就把 tiling 字段、设计文档与 UT 断言一并对齐到 1，预算保守高估是安全方向但单核处理量下降。

**UB 容量探针数据（950 实测）。** 接口报告可用 UB 253952B；单份物理缓冲可写到 262144B；2 份时每份最多 131072B，3 份时每份最多 87360B；把 TQue 模板深度从 2 改成 4，上界不变。超界的表现是触及缓冲尾部后流同步返回 507035。分预算时每个队列按实际 `份数 × 每份字节数` 计入。

**双缓冲要有两个活动 tile 才有重叠可赚。** 串行 CopyIn、Compute、CopyOut 循环里，深度 2 的收益是相邻 tile 的搬入搬出与计算重叠。按 UB 预算把 tile 放大到填满时，每核活动 tile 数（loopTimes = CeilDiv(perCoreElements, tileElements)）塌缩到 1 到 2，重叠被消除：小 shape 实测方向性回归 0.84 到 0.95x，大 shape（loopTimes 仍大于等于 10）靠更少更大的搬入描述符获益 1.11 到 1.27x。守卫：放大后每核 loopTimes 大于等于 2 才采用，否则回退固定小 tile；同时核对 DataCopyPad 的 blockLen 不超 uint16 上限（max(dtypeSize)×元素数 ≤ 65535），预算公式与 kernel InitBuffer 逐槽一致且留余量，余量接近零时容量稍小的设备会报 507015。

**单缓冲常驻换请求数是已证伪的路。** 把分片多次装载改成单缓冲整块常驻、想省搬运请求数时，先算两个量：分片数 kTiles 在目标 shape 的实际取值，等于 1 时改动是恒等变换；原实现的队列深度，大于等于 2 时改单缓冲要加双向硬闭环，整块落地才能发第一条计算指令，流水重叠被拆掉。实测两个可信刻度均零收益（-0.04%）。判别问题是：这步改动是在增加复用次数，还是只在合并请求。前者才可能有真收益，后者大概率负收益。

**动队列要连事件一起核对。** 删一个看似无消费点的 TQue 会改变队列隐式分配的事件 id 编号；kernel 里另有不带显式 event id 的 SetWaitFlag 时，编号重排会让它撞上别的队列事件，跨轮复用闭环被破坏，表现为精度稳定失败（实测 max_abs 5.43e-3 越过 fp16 容差 5e-3，回退即恢复）。队列数量本身是同步契约的一部分，要动就同时把手工事件改成显式 FetchEventID 分配。多阶段共享槽位时，各阶段的槽字节数、轮转索引与 stride 必须一致，偏移为零的首轮可能掩盖错误。

## 验证与边界

- 队列深度与份数的区分、tiling 字段死配置：950、CANN 9.1.0 逐行代码核对，修复后 UT 105/105、ST 与修复前逐位一致（交叉验证 kernel 不读该字段）。
- UB 容量探针：950 上按 32B 步长扫描单队列分配，边界数据如上；换设备或换 CANN 版本先重扫一次。
- tile 放大边界：950 策略引擎多算子实测（mask 类、归约类），回归与获益数字如上；结论限串行三段循环加深度 2 双缓冲的形态。
- 单缓冲常驻反模式：950 上 SparseFlashAttention 的 A/B（同二进制开关切换），kTiles 等于 1 的两个可信刻度零收益；kTiles 大于 1 的刻度差异在噪声带内不可判读。
- 深度 2 改 4 不改变 UB 上界只扫了单队列场景；多队列并存时的份额核算要用各队列的预算公式。

## 来源与关联

- 来源：bufnum_not_double_buffer_switch.md（`ops/ascendc/runbooks/compilation/`），支持四处核对、死配置实例与容量探针；double_buffer_template_queue_occupancy_and_event_closure.md 与 buffer_ownership_and_slot_layout.md（`ops/ascendc/guides/`），支持占用约束、事件闭合与槽位一致性；tile_enlarge_double_buffer_overlap_loss.md 与 antipattern_single_buffer_residency_vs_double_buffering.md（`ops/ascendc/optimizations/ascendc_performance_strategy/`），支持放大守卫与常驻反模式的实测边界。
- TQue 误用导致的挂死见 [AllocTensor 当临时分配致挂死](../../debugging/runtime-faults/tque-alloc-without-free-hangs.md)。
- TBuf 流水的显式事件见 [TBuf 流水必须用显式事件建跨管序](manual-tbuf-pipeline-explicit-events.md)。
- UB 预算的整体规划见 [UB 分区按占用比例选收缩动作](../memory-layout/ub-partitioning-resident-buffers.md)。
