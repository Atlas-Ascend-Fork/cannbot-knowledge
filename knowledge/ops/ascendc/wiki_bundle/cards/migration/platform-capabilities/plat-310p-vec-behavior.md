---
title: 310P 向量 API 三个行为边界：非对齐目的地址合法，调用有固定开销，硬件归约不提速
summary: 310P（dav-m200）上向量 API 的目的地址与元素个数可以非对齐，32B 约束属于 DataCopy；每次向量 API 调用有约 450 到 500 周期、与长度无关的固定开销，行密小 shape 瓶颈在调用次数；硬件归约指令可用但只减指令数不减时间，VEC 流水按元素吞吐计费。
use_when:
  - 在 310P 上给向量 API 传了非 32B 对齐的目的地址偏移或非整 AE 的元素个数，犹豫要不要拆头尾
  - 把手写归约树换成 WholeReduceSum 后耗时纹丝不动，不知道指令数为什么不是杠杆
  - 每行只有一两百元素的短行循环里堆了几百次 Cast、Muls、Exp 调用，kernel 耗时降不下来
platforms: [310p]
exec_model: [simd]
scope: [kernel]
tags: [domain/compute-vector, domain/migration, mechanism/platform-capability, mechanism/instruction-throughput, mechanism/launch-overhead, technique/ab-compare, api/Adds, api/WholeReduceSum, api/ReduceSum, api/ReduceMax, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/ol_669_dav_m200_unaligned_dst_vec_ops_are_legal_arbitra.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/ol_672_dav_m200_per_vec_api_call_fixed_cost_450_500_cyc.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/ol_682_hardware_reduce_intrinsics_collapse_instruction.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/vector_row_loop_block_batching_equal_length.md
---

# 310P 向量 API 三个行为边界：非对齐目的地址合法，调用有固定开销，硬件归约不提速

## 适用条件

- 适用于 310P（Ascend310P3 / dav-m200）上用 SIMD 向量 API 写的 kernel。非对齐合法性与固定开销在 CANN 9.1.0 上实测，硬件归约结论在 CANN 9.0.0 上经性能地板探针与 msprof 佐证。
- 不覆盖 A2、A3、950：950 的 VEC 流水是发射约束，指令数是有效杠杆，与本卡的元素吞吐约束结论相反。跨平台搬用前先按本卡要点重新判定流水瓶颈。也不覆盖 Cube 指令与 MTE 搬运指令的行为。

## 要点

**先分清 32B 约束属于哪条流水。** 32B 对齐是 DataCopy（MTE）的要求；310P 的向量 API（V 流水）目的地址偏移与元素个数都允许非对齐。实测 `Adds(buf[off], src[skew], 0, n)` 在非对齐 off 与非整 AE 的 n 上，两组共 51 与 177 个非对齐几何全部数值正确（CANN 9.1.0）。把 DataCopy 的 32B 约束套到向量 API 上，会白白增加头尾拆分的指令与复杂度。

**每次向量 API 调用有固定开销。** 成本结构是固定开销（发射、地址与掩码准备、流水排队）加与 calCount 近似线性的计算成本；dav-m200 上单次固定开销约 450 到 500 周期，与长度无关。pad 类 shape 的实测分解：每行一次 Adds、每核 1207 行用时 378us，而 vendor PadV3 在同一 shape 上约 60 周期每行（CANN 9.1.0）。判别方法：数一遍每 launch 的向量 API 调用次数，每行只有一两百元素而调用次数上几百时，瓶颈是调用次数而非带宽；msprof 的 `op_summary*.csv` 里主 kernel 的 `vec` 列可以做前后对照。

**行密小 shape 的处理是行块化，仅限等长纯逐元素链。** 一次调用只接受一个 calCount，且同时作用于所有操作数，所以所有操作数在这一段必须连续且物理长度不小于 calCount。逐条列出每个操作数的物理长度，任何一个小于 calCount 就不能合并，LocalTensor 切片不会报错，错的是数值。实测案例：64 行乘 5 条指令共 320 次调用，合成 2 个 32 行块后只剩 10 次，单 kernel 耗时降到块化前的 0.937x（约 -6.3%），与同轮另一项改动叠加到 0.854x；块尺寸没有取 64 行是因为两个满 tile 暂存加中间量会超 UB 预算，32 行块在发射次数与 UB 之间取平衡。

**两类链不能块化。** 含每通道一个标量参照的链：参照切片只有每行的长度，块化后 calCount 超过切片长度会越读相邻 UB，数值随带边界跳变。含 clamp（Maxs、Mins 加标量参照）的链：块化后即使修掉越界仍出现随 UB 布局漂移的错坏，最终整体回退逐行，这类组合要逐段二分、不能一次全上。块化的错坏常表现为部分行偏移，最终精度门可能仍在门限内，要用同构仿真看逐行误差（ring 级误差约 1e-05）再宣布成功。

**硬件归约指令存在，但在 310P 上不提速。** WholeReduceSum、WholeReduceMax、BlockReduceSum、BlockReduceMax（vcadd、vcmax、vcgadd、vcgmax）在 dav-m200 上已实现且数值正确，依据是 CANN 安装树内 dav_m200 的 kernel_operator_vec_reduce_impl.h 与 Ascend310P3.ini（fp32 下六条归约都在列）。但每次硬件归约只把一个 256B（64 个 fp32）repeat 压成 2 个输出，折叠的是指令条数；m200 的 VEC 流水按元素吞吐计费，1024 元素求和无论写成十层折半树还是 3 次硬件归约，读加的元素量一样。实测性能地板 105302us 对基线 104404us，无提速；msprof 显示 aiv_vec_ratio 0.849 而 mte2_ratio 只有 0.109，确认瓶颈在 VEC 流水。判断顺序：先看 msprof 比值确认 VEC 是瓶颈，再判定它是发射约束还是元素吞吐约束；310P 的归约密集 kernel 属于后者，杠杆是减少元素工作量（稀疏化、算法级改动），指令条数不是。

**count 形式归约的两个顺带结论。** ReduceSum、ReduceMax 的 `ReduceSum(dst, src, tmp, count)` 形式内部自带任意 count 掩码（bodyCount=64 加 repeatTime=count/64 加尾块），能正确掩掉 softmax 行部分 Exp 后的 -inf 尾部；sum 对尾部不安全，max 安全。sharedTmpBuffer 只要约 2 乘 repeatTime 个元素，按 count 个元素预留是浪费。

## 验证与边界

- 非对齐合法性来自两组非对齐几何的全通过（310P，CANN 9.1.0）；固定开销 450 到 500 周期来自 pad 形状的实测分解与单例 profile。
- 固定开销主导的归因是推断：依据是计算量不变、调用次数减少数十倍、耗时随之下降，没有做同调用次数只换 calCount 的对照实验。0.937x 与 0.854x 来自相邻两次单例 profile 的差值，两项改动之间只改了对应一段，不是独立 A/B。
- 行块化结论只在 310P 验证；A2、A3 上固定开销占比未测，可迁移的只有减少发射次数的思路。
- 硬件归约无提速：treeW 至 2048 的 softmax 探针（CANN 9.0.0），105302us 对 104404us 基线。950 上同一手法有效，结论不迁移。
- 归约指令存在性由 CANN 安装树头文件与 ini 核对，未查到 ISA 文档佐证；换 CANN 版本后先确认 tmp 缓冲需求与掩码行为是否变化。

## 来源与关联

- 来源：ol_669_dav_m200_unaligned_dst_vec_ops_are_legal_arbitra.md（`ops/ascendc/runbooks/performance/`），支持非对齐目的地址与非整 AE 元素数合法；ol_672_dav_m200_per_vec_api_call_fixed_cost_450_500_cyc.md（同目录），支持单次调用 450 到 500 周期固定开销与调用次数瓶颈的判定；ol_682_hardware_reduce_intrinsics_collapse_instruction.md（同目录），支持硬件归约不减时间、tmp 缓冲尺寸与 count 掩码行为；vector_row_loop_block_batching_equal_length.md（同目录），支持行块化的做法、收益数值与两类失效边界。
- 950 上按指令分档的吞吐对照与除以标量改乘倒数见 [向量指令吞吐相差约 16 倍](../../optimization/compute-efficiency/vec-instruction-throughput-tiers.md)。
- 32B 约束真正适用的地方（MTE 搬运）见 [DataCopy 与 DataCopyPad 的 32B 对齐陷阱](../../implementation/data-movement/datacopy-32b-alignment-traps.md)。950 上向量 API 的基址与切片仍须 32B 对齐，本卡的非对齐结论不迁移，见 [向量 API 基址与切片须 32B 对齐](../../debugging/runtime-faults/err-507035-vector-32b-align.md)。
- 标量归约链在 950 上改成折叠树加硬件归约有收益，见 [标量归约链改成折叠树加硬件归约](../../implementation/compute/scalar-reduction-vector-tree.md)。
