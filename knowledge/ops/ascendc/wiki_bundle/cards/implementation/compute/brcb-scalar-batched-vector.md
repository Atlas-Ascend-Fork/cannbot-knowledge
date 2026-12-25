---
title: 标量广播改 Brcb 或 BroadCast、逐行调用改批量：按 API 层级与平台选写法
summary: 逐行 GetValue 加 Muls 或 Divs 的标量循环让标量与向量单元交替阻塞。改法有四条：Brcb 硬件广播加一次宽 Mul（950 实测最高 25.3 倍）；BroadCast 高阶 API 展开加一条 Mul（A2，行数小于 4 反而变慢）；行共享操作数置 repStride=0（A3 推荐高维切分重载；A2 的 level-2 Mul 用该组合实测数值全错，须退到 level-0 加位图 mask）。
use_when:
  - for 循环里逐行 GetValue 取标量因子再逐行 Muls 或 Divs 整行，行数大、每行宽度小
  - 想把标量放进 UB 的 LocalTensor 切片直接传给 Muls，省掉标量流水的同步
  - BinaryRepeatParams 里 src1RepStride=0 广播后形状对但数值全错
  - 环形流水里对队列 slot 张量原地 RowDivs，输出随机垃圾
platforms: [950, a2, a3]
exec_model: [simd]
scope: [kernel]
tags: [domain/compute-vector, mechanism/scalar-bound, mechanism/repeat-mask, mechanism/api-difference, technique/vectorize-scalar, api/Brcb, api/BroadCast, api/Mul, api/PipeBarrier, api/GetValue, api/BinaryRepeatParams]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p99_broadcast_batch_vector_ops.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/fa_a3/vec2_rescale_divide_vectorization.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/concepts/scalar_broadcast_sync_bypass.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_a3/repeat_stride_broadcast_shared_operand.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/discovered/f29_vec_mul_repstride0_cross_repeat_broadcast_910b2c.md
---

# 标量广播改 Brcb 或 BroadCast、逐行调用改批量：按 API 层级与平台选写法

## 适用条件

- SIMD kernel 里"小向量广播到大矩阵做逐元素运算"或"每行一个标量因子缩放整行"的场景，覆盖 950、A2、A3 三类平台。各写法的实测平台见下表与验证边界；行间必须独立，无跨行依赖。
- 只改实现不改数学语义；改变行块大小、softmax 合并顺序、状态存放位置属于独立实验，不在本卡范围。

## 要点

**判别：找"标量取值加逐行向量 op"的循环。** 每行一次 `GetValue` 加一次 Muls/Adds/Divs，行数大时标量发射与同步开销按行数放大，标量单元与向量单元交替阻塞；常见实现还先把行状态拷到中转 UB，多一次拷贝加一个 V_S 栅栏。每行越宽，逐行循环的相对开销越显著。

**四种改法按层级与平台选，不要跨平台照抄。**

| 改法 | 实测平台 | 要点 |
| --- | --- | --- |
| `Brcb` 广播加一次宽 Mul | 950 | `Brcb(kFull, kT, repeatTime, BrcbRepeatParams(1, 8))` 把每行标量复制进 8 元素 32B 块，随后一条 `Mul` 覆盖全量；每行 8 元素时一次成型 |
| `BroadCast` 高阶 API 展开加一条 Mul | A2 | `BroadCast<T, NDIM, BROADCAST_DIM>(dst, src, dstShape, srcShape, tmp)`，srcShape 的广播维必须为 1；输出与临时 buffer 各需行数乘行宽乘 dtype 字节 |
| 高维切分二元 op，行不变操作数 repStride=0 | A3 | repeat 各处理一行，共享操作数跨行复用；BinaryRepeatParams 字段顺序为 dstBlkStride、src0BlkStride、src1BlkStride、dstRepStride、src0RepStride、src1RepStride，单位 DataBlock（32B） |
| level-0 `Mul` 加位图 mask 加 repStride=0 | A2 | A2 上跨 repeat 广播的已验证形式；level-2 重载的同参数组合实测数值全错，见下文 |

逐行 `Muls` 改批量的收益来自指令条数下降：gRows 条 Vec 指令变两条（BroadCast 加批量运算），行数 32 时约 16 倍指令效率提升。

**repStride=0 的结论必须分清 API 层级与平台，两边都实测过且结论相反的表象有明确解释。** A3 的高维切分二元 op（带 mask、repeatTime、BinaryRepeatParams 的重载）把行不变操作数的 repStride 置 0 是推荐写法，行步长要求 32B 对齐且不超过 255 乘 8 元素（repStride 是 uint8），行数超过 255 按 255 切批，每批共享操作数不推进。A2（910B2C）上 level-2 `Mul` 的 repeat 加 src1RepStride=0 组合三次尝试均形状正确、数值全错，根因未定；同平台另两处算子用 level-0 `Mul`/`MulAddDst` 加显式位图 mask 加 src1RepStride=0 广播成功。因此不能把失败泛化成"Mul 不能广播"，也不能把 A3 的推荐直接搬进 A2 的 level-2 重载。判定纪律：此类合并先在单个 dtype 的小 case 上跑全量精度再谈性能。

**收益预检：repStride=0 只值得花在热路径。** 收益上限约等于该 op 在墙钟中的占比，占比小于 5% 时即使完全消除也过不了门槛；标量发射主导时收益显著。

**灵活标量 Muls 重载不是同步优化。** 950 上 src1 直接传 UB LocalTensor 切片的重载（以 `__NPU_ARCH__ == 3510` 门控）实测 0.974 倍，比 GetValue 加 Muls 还略慢，"绕开标量流水同步链"的假设证伪；它只省源码形式，不省同步链。同一批实验里 Brcb 版对逐行基线 758.53us 对 29.95us（25.3 倍），该倍数是每行 8 元素特形的上界，行宽大时预计收窄到 3 到 8 倍。

**同步与缓冲的边界。** BroadCast 写展开区后、Mul 读之前加 `PipeBarrier<PIPE_V>()`；两 buffer 不同时天然无冲突。环形流水里队列 slot 张量因连续流水进入长寿命状态时，不可对它原地执行广播写（RowDivs 会写出垃圾数据），须 AllocTensor 新目标，标量路径不受此限制。标量与向量 op 的舍入路径可能不同（尤其 exp 因子），按 REL 约 1e-3 阈值验证，不能假设逐位相同；尾块只作用有效行，padding 不写进输出。

## 验证与边界

- 25.3 倍与 0.974 倍为 950 实测（Ascend950PR，CANN 9.0.0，bisheng 15.0.5，单 AIV 单 block，64 行每行 8 元素外放大 512 轮）；A3 的 Vec2 rescale 改写端到端增量 5% 到 8%、行数小于 4 时开销反超为 A2 实测；A2 的 level-2 失败为单算子三次尝试观测。
- Brcb 广播要求行状态在 UB 中按行可读；UB 需容纳广播展开缓冲，放不下时回标量或缩行块。gRows 小于 4 时不值得做 BroadCast 改写。
- 行数不小于 8 时 Brcb 占优的方向稳健，幅度依赖行宽，落到具体算子前按 shape 复测；双 AIV 与多 block 并行未测，同 shape 多 block 各自获得同比例收益属推断。
- bisheng 重构标量调度后，灵活标量重载的结论需要复跑；A2 的 level-2 失败根因未定，换编译器版本先小 case 复验再下结论。

## 来源与关联

- 来源：p99_broadcast_batch_vector_ops.md（`contrib/ascendc/optimizations/evolution_strategies/cards/`），支持 BroadCast 批量写法与参数约束；vec2_rescale_divide_vectorization.md（`ops/ascendc/optimizations/ascendc_performance_strategy/fa_a3/`），支持 Brcb 广播改写与队列 slot 原地限制；scalar_broadcast_sync_bypass.md（`ops/ascendc/concepts/`），支持 25.3 倍与灵活标量证伪的实测；repeat_stride_broadcast_shared_operand.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_a3/`），支持 repStride=0 写法与收益预检；f29_vec_mul_repstride0_cross_repeat_broadcast_910b2c.md（`contrib/ascendc/optimizations/evolution_strategies/discovered/`），支持 A2 上 level-2 与 level-0 的层级区分。
- 向量指令吞吐与逐行调用的固定开销见 [向量指令吞吐分级](../../optimization/compute-efficiency/vec-instruction-throughput-tiers.md)。
- 标量循环向量化的一般边界见 [标量循环改向量](scalar-loops-vector-ops.md)。
- 队列 slot 跨迭代复用的竞争背景见 [跨迭代缓冲复用竞争](../../debugging/runtime-faults/loop-carried-buffer-reuse-race.md)。
