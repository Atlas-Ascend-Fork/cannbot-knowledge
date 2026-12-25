---
title: UB 复用三法：InitBuffer 池化、TQueBind 双向复用、临时空间分时共享
summary: UB 或 Init 固定开销紧张时按场景选手法：Init 期一批同构 TBuf 的描述符成本用池化削掉；同 shape 读改写数据用 TQueBind 把 VECIN、VECOUT 两块合成一块；生命周期不重叠的临时空间分时共享同一块 TBuf。三条路各有同步前提，缺序的后果是数据错乱或静默崩溃。
use_when:
  - profiling 里 aiv_scalar 占绝对多数，且每核数据最少的核标量时间反而最高
  - 同一份数据从 GM 搬入、改完再写回，VECIN 和 VECOUT 各占一份 buffer
  - SoftMax 这类高阶 API 的临时空间和普通计算阶段的临时空间轮流使用
  - 阶段之间共享 buffer 后出现运行期数据错乱或精度退化
platforms: [950, a2]
exec_model: [simd]
scope: [kernel]
tags: [domain/memory-layout, domain/synchronization, mechanism/buffer-reuse, mechanism/pipe-dependency, mechanism/sync-overhead, technique/reuse-buffer, technique/explicit-sync, api/InitBuffer, api/TQueBind, api/GetPhyAddr, api/TPipe, api/SoftMax]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/init_buffer_pool_consolidation.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/memory/tquebind_reuse_and_intermediate_compute.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/memory/high_level_scratch_reuse_and_tpipe_reset.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p89_ub_api_temp_buffer_sharing.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p22_tquebind_bidirectional_reuse.md
---

# UB 复用三法：InitBuffer 池化、TQueBind 双向复用、临时空间分时共享

## 适用条件

- SIMD 写法的 UB 规划。三条手法按场景选用：InitBuffer 池化在 Ascend 950 上经成对实测验收；TQueBind 双向复用与临时空间共享的配方来自标注 a2 的 playbook，未附独立实测数字；TPipe::Reset 语义来自 API 指南（草稿级）。
- 310P 与 910 等其他平台未验证；共享缓冲的同步序要求按流水机制在各平台应成立，事件与接口形态先按所用版本核对。
- 不覆盖 L1/L0 的复用与跨核 workspace，不覆盖队列深度与物理份数的区分，也不覆盖纯分区收缩（缩 tile、降份数），这些各有单独的卡。

## 要点

**先判别走哪条路。**

| 场景信号 | 手法 | 收益 |
| --- | --- | --- |
| Init 期一批同构普通 TBuf，每核每次 launch 都付描述符成本，标量管道占绝对多数 | InitBuffer 池化 | 削 Init 固定开销 |
| 同 shape 数据读改写，VECIN、VECOUT 各一份等大 buffer | TQueBind 双向复用 | 两块合成一块，省约一半 |
| 几个计算阶段或高阶 API 的临时空间生命周期不重叠 | 分时共享同一块 TBuf | 峰值占用取各阶段最大值 |

**InitBuffer 池化只动 Init 面。** 判别信号（950 实测）：aiv_scalar 占 aiv_time 的 84.5% 到 85.2% 且与数据量反向相关，每核数据最少的核标量时间反而最高，属固定开销主导。做法：一个池 TBuf 一次 InitBuffer，容量取各子缓冲字节数之和（各自按 32B 上取整），子缓冲按固定 32B 对齐偏移切分，偏移从 tiling 字段算出；一次池级 GetPhyAddr 加偏移派生替代逐缓冲 GetPhyAddr。实测（Ascend 950，融合归一化算子）：InitBuffer 14 改 4、Init 期 GetPhyAddr 11 改 1，wall geomean 4.5680 到 4.2062us（1.086x），aiv_scalar 减 0.359us，精度 9/9 全过。红线：偏移必须与 InitBuffer 内部同样的 32B 上取整规则逐字一致，漏一处上取整或偏移重叠会静默改写相邻子缓冲；池化后相邻子缓冲共享同一 UB 页，越界写不再被独立 TBuf 边界拦下；队列缓冲必须排除在外，池化只覆盖普通 VECCALC TBuf。Init 不在关键路径（blockDim 远小于核数、或被其他工作遮蔽）时收益被摊薄。

**TQueBind 省的是两块等大缓冲的一半。** 适用：输入输出同 shape，读改写。`TQueBind<VECIN, VECOUT, NUM_ONE>` 只占一份 UB：Alloc 从 VECIN 侧取块，搬入后 EnQue、DeQue 完成 VECIN 到 VECOUT 的状态转换，原地计算，写回 GM，FreeTensor 归还。同步前提：搬入走 MTE2、计算走 V、搬出走 MTE3，共享缓冲要把 MTE2 到 V 到 MTE3 的全链序建立起来，还要等 MTE3 最后一次消费完成后才能复用；只摆一个 MTE2_V 事件覆盖不了 V 到 MTE3。EnQue 之后必须 DeQue 才能再改同一块，句柄传递不会自动产生未修改副本；FreeTensor 放在写回之后，提前释放会让在途搬运写非法内存。样例里的 SetWaitFlag 写法未经 SDK 核对，按所用版本的接口合同选同步形式。NUM_ONE 意味着这条路径无法双缓冲：带宽受限、需要流水重叠的路径不要换成 TQueBind；省出的空间可以让主路径扩 tile 或做预取。多路数据流可以一路 TQueBind、一路普通 TQue 双缓冲并存；多个 TQueBind 并存本身不要求 SyncAll。

**临时空间分时共享看生命周期。** 前提：前一阶段的最后消费者与后阶段的首个写者不重叠，阶段之间有屏障（PipeBarrier 或 SyncAll）保证串行。全部互斥且同起点时，容量取各阶段真实字节需求的最大值，对齐取最严格者；有并发对象时按同时存活集合与布局计算，单点取最大值不够。高阶 API 的临时空间需求按对应版本、shape、dtype 的空间查询或 tiling 合同确定，profiling 不能替代最小容量。API 的输出实参和临时区实参要分开看：输出还要给下一阶段用时，把它所在区域当临时区覆写就错了。不同阶段可以用不同 dtype 各自建视图，类型转换不能用 reinterpret 代替。PIPE_V 只约束 Vector 域，覆盖不了 GM 写出、跨核与 Matmul 异步完成。

共享改造后的常见故障对照：

| 现象 | 原因 |
| --- | --- |
| 编译报 UB overflow | 共享区大小算错，max 漏项或小于 API 文档的临时空间需求 |
| 运行期数据错乱 | 阶段之间缺屏障，共享区被同时读写 |
| 精度退化 | 共享区 dtype 与 API 要求不符，API 要 fp32 而区分配成 fp16 |
| 性能无变化 | 只合并了分配，没有实际减少中间读写或搬运 |

**TPipe::Reset 的边界。** Reset 释放其管理的资源并把 eventId 等状态恢复初值。Reset 前相关计算、DMA、队列与事件都要完成；Reset 后旧 LocalTensor 与事件身份不可沿用；另建一个 TPipe 不会多出一份物理 UB；host 分配的 GM workspace 容量不随 Reset 变化。

## 验证与边界

- 池化的全部数字来自 Ascend 950 上单算子的成对实测（ABBA 配对 4/4 对、12/12 case 全胜），一次优化实验；单次 InitBuffer、GetPhyAddr 的绝对成本未直测，收益归因靠 aiv_scalar 的实测差值。其他算子先用 profiling 确认 Init 固定成本暴露在关键路径上再动手。
- TQueBind 节省 50% 指两块等大输入输出缓冲合计的一半；其余常驻区、scratch、队列份数不会自动减半。depth 为 1 的样例不能推出 TQueBind 深度永远只能为 1，队列深度也不等于 InitBuffer 物理份数，按所用接口的重载与约束选择。
- 分时共享直接减少的是分配峰值，未必减少搬运指令；地址复用本身推不出流量收益，要有实际去掉中间读写或更大 tile 减少轮数才可能间接收益。
- 两份指南（TQueBind、scratch 共享）为草稿级结论，三份 playbook 与策略卡为 stable；950 以外平台按机制推断。

## 来源与关联

- 来源：init_buffer_pool_consolidation.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持池化的判别信号、红线与全部实测数字；tquebind_reuse_and_intermediate_compute.md 与 high_level_scratch_reuse_and_tpipe_reset.md（`ops/ascendc/guides/memory/`），支持复用边界、同步前提与 TPipe::Reset 语义；p89_ub_api_temp_buffer_sharing.md 与 p22_tquebind_bidirectional_reuse.md（`contrib/ascendc/runbooks/performance/`），支持共享与双向复用的配方和故障对照。
- 分区收缩与常驻缓冲的整体规划见 [UB 分区按占用比例选收缩动作](ub-partitioning-resident-buffers.md)。
- TQue 队列深度与双缓冲生效的核对见 [队列深度与物理缓冲份数是两回事](../sync-and-pipeline/tque-depth-double-buffering.md)。
- UB 步幅与 bank 冲突见 [UB 步幅与 bank 冲突](../../optimization/memory-and-cache/ub-bank-conflict.md)。
