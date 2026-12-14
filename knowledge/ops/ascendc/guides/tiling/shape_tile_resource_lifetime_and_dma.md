---
type: Guide
title: Shape 分块的资源生命周期、有效任务与 DMA 字段
description: 联合检查物理缓冲生命周期、有效任务和 DMA 字段范围，避免按逻辑变量或启动块数核算。
tags:
- task.implementation
- topic.implementation.tiling
status: draft
sources:
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/a7893e5a0bc2712c0f60c5242ecc0e9480347bfc/skills/ascend-op-workflow/references/tiling/resource-lifetime.md
  role: primary
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/e5e95d15403190acff21cd092e65c2b0f75f661f/skills/ascend-op-workflow/references/tiling-knowledge/common/resource-lifetime.md
created_at: '2026-11-27T01:50:13Z'
updated_at: '2026-11-28T01:13:56Z'
platforms: []
---

# Shape 分块的资源生命周期、有效任务与 DMA 字段

## 物理资源决定分支是否可行

先用目标平台与 SDK 取得容量、可用核心、队列和事件约束。沿用 [UB 分区字节与别名](../memory/ub_partition_byte_accounting_and_copy_aliases.md)、[双缓冲槽位与参数驻留](../memory/double_buffer_slot_counts_and_resident_parameters.md)、[队列与事件闭环](../synchronization/double_buffer_template_queue_occupancy_and_event_closure.md) 的原生规则。所需空间按物理槽 `i` 计算，`reserve + Σ copies_i·align_up(slotBytes_i, a_i) ≤ U`。逐槽或逐行独立对齐时先对齐后相加。`reserve` 只含未逐项列出的预留。混合槽的代入见[混合精度 tile](mixed_precision_tile_alignment_budget.md)。

- 队列两个物理槽就是两份数据，另有独立常驻副本时才再加一份。深度 2 仅支持构造双缓冲，实际重叠还依赖有多轮搬算、事件配对及有效工作量。
- 统计遍和输出遍能取工作集的 `max`，仅当共用同一批物理槽且依赖闭合，或已证明释放并安全重新初始化。两组分别 `InitBuffer` 的独立分配在生命周期重叠时相加。`FreeTensor` 归还队列槽，不能单独证明底层分配已释放。`Reset` 前核等待条件，重新初始化后核槽、事件和参数值。
- 反例，预算 24 KiB，统计遍和输出遍各实际分配一个 16 KiB TBuf，并且两块保留到同一 pipe 结束。逻辑上分两遍也需 32 KiB；若通过同一 16 KiB 槽合法复用，才是 16 KiB，另算跨遍统计和预留。独立 scratch 或 GM 中间量仍保留至最后一个消费者结束。
- `Q` 个独立任务、实际 launch 的块、有效非空块和目标可用执行单元分别核对。尾波与空块会影响分发；若空块仍属于同步域，应按实际屏障合同参与。AIC/AIV 混合路线分开算其任务、缓冲和事件。

## 让 Host 的公式能装进 Device 的字段

以[整数范围与守卫](integer_range_proofs_and_guard_semantics.md)为基础，明确每个字段的单位、声明位宽、实际最大用量以及尾部范围。非负 `x` 和正 `a` 的向上整除可用 `x/a + (x%a != 0)`。对齐乘法还须单独查结果能否表示。`INT32_MAX` 除 4096 向上取整是 524288；它按 32 对齐需要 2147483648，已超 int32。

若某 DMA 字段确为 16 位无符号**字节数**，FP16 的 `H=32768` 会产生 `2H=65536`，窄化为 0。乘前转宽，先检查合法单位、最大值、搬运对齐及同调用的 stride/repeat 等限制，再选择分片。32767 个元素仅是此字节字段单独给出的上界，实际合法长度还受其他限制。接口若按元素或 block 计，这个阈值不能搬过去。

512 项一块处理 5000 项时，第 10 块只剩 392 项。循环、读写、mask 和有效输出都以 392 为上界。目标 API 所需 padding 另核物理分配，并依据归约或索引语义决定是否允许参与。量纲和成本另见 [选型代价与计时范围](shape_tiling_costs_and_runtime_scopes.md)。

## 把候选工作集落到 API 参数

| 具体接口 | Tiling 至少要交接的量 | 选型影响 |
| --- | --- | --- |
| [TPipe::InitBuffer](../../apis/simd_api/basic_api/resource_management/t_pipe/init_buffer.md) 的队列重载 | `num` 是物理块数，`len` 是每块字节并按该接口补齐。还应记录每个槽的最后读者与归还位置。 | FP16 的 37 项每物理行 74 B，按 32 B 补齐为 96 B。按行安排两片 8 行 tile 时，这一队列要 1536 B。若将 8 行作为一个紧凑块去分配，实际布局和每行起点随之改变。 |
| [DataCopyExtParams](../../apis/simd_api/basic_api/aux_data_structures/data_copy_ext_params.md) 的 Normal GM↔UB 扩展搬运 | 两向的 `blockLen` 均为有效字节。GM stride 按字节间隙，UB stride 按 32 B 块间隙。实际行距、每块填充和方向应随字段一起记录。 | FP16 37 项的 GM 行距为 80 B，UB 行距为 128 B，且基础 UB 行占 96 B 时，GM→UB 的 `blockLen=74,srcStride=6,dstStride=1`。反向在相同行距合同下交换两个 stride 的角色，写回仍为 74 B。 |
| [DataCopyParams](../../apis/simd_api/basic_api/aux_data_structures/data_copy_params.md) 的普通 DataBlock 参数 | 使用实际重载的长度和间隙单位，说明合法整块范围。 | 将上例的 74 B 当成 74 个 DataBlock 会生成不同传输量。普通重载覆盖不到的尾部需要该平台支持的尾部处理。 |

上例针对 Normal 路径无额外显式补位的约定。若用 Compact 或不同重载，行距从实际搬运规则重算。对上下两行放不同值，核对第二行首地址和最后一行的真实写出范围。尾行后放哨兵可区分描述符写过界、整行对齐地址偏移以及仅在计算域消费了 dummy 三类错误。填充的中性值按运算设置。[多行搬运的完整字段和范围](../data_movement/datacopypad_rows_and_padding.md)
