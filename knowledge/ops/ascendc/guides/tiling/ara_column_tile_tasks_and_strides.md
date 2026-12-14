---
type: Guide
title: 中间轴归约的列组任务与物理行距
description: 从原始轴与 stride 压缩出 AR、ARA 或多段归约，推导保留列的任务编号、分段状态与写回地址。
tags:
- task.design
- topic.compute.reduction
- topic.implementation.tiling
status: draft
sources:
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/e5e95d15403190acff21cd092e65c2b0f75f661f/skills/ascend-op-workflow/references/tiling-knowledge/reduction/patterns.md
  role: primary
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/a7893e5a0bc2712c0f60c5242ecc0e9480347bfc/skills/ascend-op-workflow/references/tiling/vector-recipes.md
created_at: '2026-11-26T06:39:58Z'
updated_at: '2026-11-28T01:13:56Z'
platforms: []
---

# 中间轴归约的列组任务与物理行距

## 按地址关系压缩 shape

按算子接口将合法 axes 归一化，保留轴记 A，归约轴记 R。记录原输出 shape 和 `keepdim` 规则后，可省去允许消除的长度 1 维。仅在真实布局支持连续折叠时合并相邻同类维；一般行主序非单例相邻维要求 `stride[i]=shape[i+1]*stride[i+1]`。转置或切片视图可使用原 stride 嵌套寻址。零长度归约域的结果按原算子合同处理。

| 连续输入与归约轴（从 0 起） | 压缩后和处理单元 |
| --- | --- |
| `[2,100,4]`，axes=`[1,2]` | `A,R,R → [2,400]`。两行各归约连续的 400 项，按 AR 求整行或分段。 |
| `[32,1024,128]`，axis=`1` | `A,R,A`。每个输出保留一个前缀及一个末轴列坐标，跨 1024 行求统计。 |
| `[2,3,4,5,6,7,8]`，axes=`[1,2,4]` | `A,R,R,A,R,A,A → [2,12,5,6,56]`。固定某个输出 `(i,j,k)`，对 `u∈[0,12),v∈[0,6)` 的 72 项归约。输入元素偏移为 `((((i*12+u)*5+j)*6+v)*56+k)`。若把两个 R 合为连续的 72 项，会跨入别的保留坐标。 |

最外轴归约可令 `A1=1`；所有连续维都归约时合成一个 R，令 `A1=A0=1`。对于交替 A/R 的输入，内层循环先在固定的保留坐标上得到部分结果，外层归约维只合并同一输出坐标。保留轴的实际地址与输出维重建见[归约轴映射与全载、分载设计](../reductions/axis_mapping_and_load_partition.md)。

## 给列组分配任务

连续输入 `[A1,R,A0]` 沿中间轴 `R` 归约。每个任务固定一个 `a1`，处理 `A0` 上最多 `B_A>0` 列和完整 R。独立输出任务数为 `Q=A1*ceil_div(A0,B_A)`。同一核把 R 分几次装入只改变核内循环。若将同一列组的 R 分给多个核，要另计局部统计和跨核合并。

例取 `[32,1024,128]`、`B_A=32`，得到 128 个输出任务。在每行 32 B 对齐、没有额外行间空隙的 UB 布局下，一个 FP16 全载输入槽占 `1024*align_up(32*2,32)=65536 B`。若同形 FP32 临时槽同时存活，两槽合计 196608 B。这只是输入和转换槽的小计。估算 FullLoad 峰值时，还要加上同一时刻存活的输出、统计、额外缓冲和 RA 归约 API 所需的临时空间。按目标 SDK、实际 shape、dtype 与重载查询临时空间需求，再与可用 UB 比较。

输入的 GM 元素偏移是 `(a1*R+r)*A0+a0`。该示例中相邻 `r` 的行起点相隔 128 个元素，单次只取连续的 32 列。把整个紧凑 UB 槽当作一段连续 GM 输入会读到其他列组。用 `A0=10,B_A=4` 可检查最后一组仅写回 2 列。GM 步长、UB 物理行距和 API 的归约计数分别核对。

令 `G=ceil_div(A0,B_A)`，线性任务 `q` 的前缀为 `a1=q//G`，首列为 `j=(q%G)*B_A`，有效宽 `w=min(B_A,A0-j)`。输入第 `r` 行基址为 `(a1*R+r)*A0+j`；紧凑纯归约输出基址为 `a1*A0+j`。可以逐行搬运或使用合法的带步长 DMA。单行搬运 `w*e` 字节，GM 行首间距为 `A0*e` 字节，行间空隙为 `(A0-w)*e` 字节，UB 行距按实际对齐分配。API 的行间隔字段须按本重载定义换算成字节或块。[DMA 步长单位与转换视图](../reductions/softmax_base_cast_views_and_dma_stride_units.md)

| 工作集是否容纳整段 R | 同一列组的统计与输出 |
| --- | --- |
| FullLoad | 一次载入 `R` 行各 `w` 个有效元素。使用 `Pattern::Reduce::RA` 前，先确认含 API 临时空间的峰值能放入 UB，并核对源张量在 UB 中相邻行的实际间距（元素数）与该重载推导的 `padLast` 一致。行距不符可能静默读错下一行。满足条件后沿第一维归约，仅取输出的前 `w` 列；容量不足可缩小列组或改用 RowSplit。[F28：910B2C 的临时空间和行距反例](../../../../contrib/ascendc/optimizations/evolution_strategies/discovered/f28_reduce_ra_workspace_and_stride_910b2c.md) |
| RowSplit | 每次装 `h<=R` 行，末段取 `min(h,R-start)`。按列累计 `w` 个 sum / max 或可合并的统计元组，所有 R 行完成后才可写纯归约输出。容量含输入、每列状态、转换、结果和 scratch。 |

后续将列统计广播回行时，可在目标支持的向量重载中令统计操作数的 repeat stride 为零，按合法 repeat、掩码和有效列数执行。带索引的极值则同时维护每列的值和全局归约坐标，并沿用并列与 NaN 规则。纯输出切分保持每个列组一个最终写者。[索引与并列语义](../reductions/index_tracking_and_tie_semantics.md)
