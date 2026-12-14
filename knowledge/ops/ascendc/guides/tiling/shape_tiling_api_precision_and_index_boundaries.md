---
type: Guide
title: Shape 分支的 API、精度与索引表示边界
description: 核对同型搬运、缓冲别名、舍入点与全局索引能否覆盖 shape 分支的真实范围。
tags:
- task.implementation
- topic.implementation.tiling
status: draft
sources:
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/a7893e5a0bc2712c0f60c5242ecc0e9480347bfc/skills/ascend-op-workflow/references/tiling/api-precision.md
  role: primary
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/e5e95d15403190acff21cd092e65c2b0f75f661f/skills/ascend-op-workflow/references/tiling-knowledge/common/api-precision-notes.md
created_at: '2026-11-27T01:50:13Z'
updated_at: '2026-11-28T01:13:56Z'
platforms: []
---

# Shape 分支的 API、精度与索引表示边界

适用于切分改变搬运、累积顺序、索引、精度或资源别名的分支。将目标 SDK 的重载和支持表、历史受控观察、数学推导分别标明。历史观察只适用于记录的版本、平台、重载与条件。

## Cast、别名与近似函数

- 同 dtype 的值按同一格式舍入在数值上可为恒等；需要搬运时仍应使用目标文档定义的搬运路径。[固定版本的源码观察](https://github.com/grandolantow/operator-shape-derivation/blob/e5e95d15403190acff21cd092e65c2b0f75f661f/skills/ascend-op-workflow/references/tiling-knowledge/common/api-precision-notes.md)记录了 CANN 9.2.0 / dav_c220 的 float→float 重载：`CAST_NONE` 分支执行 `DEBUG_ASSERT(false)` 后退出，没有拷贝指令。它只用于提醒查明重载行为，不能从名字推断当前任意平台的支持情况。
- 数学上支持原地运算只说明依赖结构。缓冲完全重合、部分重叠、异步读写和跨分段执行分别核 API 的合法性。无法证明时按独立槽入账，见 [物理资源生命周期](shape_tile_resource_lifetime_and_dma.md)。
- 如果替换 sqrt、Rsqrt、exp 路径或加精化，先查看 [Rsqrt 初值域与精化](../precision/rsqrt_refinement_state_and_domain.md)，再核[原舍入链](../precision/rounding_chain_modes_and_narrowing_preconditions.md)及[特殊值合同](../precision/inf_nan_reference_policy_and_decision_states.md)。目标 dtype、输入范围和舍入点会改变结果，数学误差式不能承诺真实 API 的误差上限。[同一份近似数学源码注记](https://github.com/grandolantow/operator-shape-derivation/blob/e5e95d15403190acff21cd092e65c2b0f75f661f/skills/ascend-op-workflow/references/tiling-knowledge/common/api-precision-notes.md)中的 `vrsqrt` wrapper 观察只覆盖记录的实际头文件和 half/float 路径。

## 索引与归并边界

数值型 FP16 的连续精确整数范围包含 0 至 2048，最近偶数舍入时 2049 会变为 2048。若目标 API 明确定义为 16 位无符号位编码，才按 `0..65535` 解码。FP32 的连续精确整数上界是 `2^24`，`2^24+1` 在最近偶数舍入时会变成 `2^24`。某 tile 的局部索引可表示，不能证明加上分片或核偏移后的全局索引仍可精确表示。先检查返回格式、偏移运算和最大索引，再选格式。

极值并列须沿用原 tie 规则。如果合同要求最早出现的索引，比较全局索引并取较小者，跨核/跨 tile 同样适用。NaN 语义和有效域另按原 reference 处理。排序的 run、容量及输出归属见[归并槽位](merge_sort_output_half_and_slot_capacity.md)。

## 从 API 合同推回候选约束

| 路径 | 进入条件及检查 | 回归用例 |
| --- | --- | --- |
| [存储向量 Cast](../../apis/simd_api/basic_api/memory_vector_compute/type_conversion/cast.md) 的 count 与 mask 路径 | count 以有效元素计。转类型的 mask 按输入和输出中较宽的类型选。核对目标支持的类型对、RoundMode、临时槽与别名，避免缩窄结果回流到要求高精度的统计。 | 取 FP16 最近偶数舍入边界 `1+2^-11`，比较先写回 FP16 后参与统计与统计后再写回。分别检查尾片计数和两路输出。 |
| [存储向量 Gather](../../apis/simd_api/basic_api/memory_vector_compute/scatter_gather/gather.md) | `srcBaseAddr` 和 `srcOffset` 为字节，实际访问按 src dtype 对齐。源与目的需要按该接口的独立内存约束规划；基址、偏移、掩码、repeat 与 UB 有效区同时满足。不能用 `uint32_t` 的类型宽度代替目标平台的偏移上限。 | 本片 FP16 源从第 3 项取数，基址为 0 时应传 6 B 偏移。把元素下标 3 作为偏移会违反对齐。检查最大合法局部地址和跨片重设基址。 |
| [MrgSort](../../apis/simd_api/basic_api/memory_vector_compute/sort_and_merge_isasi/mrg_sort.md) 的固定四路重载 | 保留序列有效长度、合法路掩码和实际 proposal 表示。文档该重载的 `elementLengths` 以 8 B 计，repeat 仅在四路等长连续、无耗尽暂停且 validBit 全开时有效。 | 让一条路仅剩 2 个 proposal、另一条路为空，并让各核归并轮数不同，分别核对 API 条件和最终 workspace 地址。 |

表中合同针对链接的 Ascend C 接口与重载；RegBase、Tensor API 或 TileLang 对应操作的参数须沿各自文档确认。需要更换实现时，保留同输入与原判据，用可区分语义的最小案例定位转换顺序、索引单位或归并消费错误。

## 实现与结果核对

更高精度累积可得到与原逐步舍入不同的结果。在原测试合同中用能区分路径的边界输入核对取舍。多输出比较提前返回时只记录实际比较项。修改多个路径后，整体结果足以确认该候选在合同内的状态；需要分析原因时再做目标差分，保留输入、构建和计时一致。
