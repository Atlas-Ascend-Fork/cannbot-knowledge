---
type: Guide
title: 逐元素算子的核间覆盖与核内尾块
description: 由字节粒度推导每核处理范围，再按该核的有效长度计算 UB 循环和最后一次读写。
tags:
- task.design
- topic.implementation.tiling
- topic.memory
status: stable
sources:
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/fc33fed50c87891c5115af1314e7b0a83067d708/skills/ascend-op-workflow/references/tiling/elementwise-budget.md
  role: primary
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/e5e95d15403190acff21cd092e65c2b0f75f661f/skills/ascend-op-workflow/references/tiling-knowledge/elewise/tiling.md
  role: supporting
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/e5e95d15403190acff21cd092e65c2b0f75f661f/skills/ascend-op-workflow/references/tiling-knowledge/elewise/patterns.md
  role: supporting
created_at: '2026-11-27T01:50:05Z'
updated_at: '2026-11-28T01:13:56Z'
platforms:
- agnostic
---

# 逐元素算子的核间覆盖与核内尾块

以下关系只依赖连续布局与整数区间。核数、对齐字节数和每核可用容量均作为输入。

对同形、各输入与输出均实际连续、每个输出只依赖同位置输入的分支，可以展平成 `N` 个元素。若含广播、非连续 stride、跨元素配对或归约，先按该算子的坐标与依赖分工。[广播、置换与间接寻址](broadcast_reuse_and_irregular_access.md)

## 核间如何覆盖输入

设 `N>0`，每元素 `e>0` 字节，可用核数 `P_avail>0`。按一种候选策略，以 `G>0` 字节为目标工作粒度，以 `A>0` 字节为块起点对齐粒度。这个起点计算假定首地址已经对齐，且按该分支的元素宽度换算。多输入地址和不同宽度各自满足搬运要求后才能共用切分。

```text
P = min(ceil_div(N*e,G), P_avail)
blockAlign = A / gcd(A,e)
block = align_up(ceil_div(N,P), blockAlign)
Q = ceil_div(N,block)
start(b) = b*block
validBlock(b) = min(block, N-start(b))       0 ≤ b < Q
```

`P` 是估算的核数，`Q≤P` 是对齐后非空的块数。一核一块时按 `Q` 分发。如果其他阶段要求更多核参与屏障，按实际参与合同处理无数据的核。`G=4096 B` 时，4100 B 可给出两个候选核，平均只有 2050 B。对齐 512 B 对 FP16 和 FP32 分别对应 256 和 128 个元素。这些数值用来演算，目标平台和测试形状决定实际取值。[核分配与阶段参与者](core_partition_counts_tail_cost_and_phase_participants.md)

## 核内每轮读写多少

依据物理槽位、API scratch 以及数据类型选定可行的 `T>0`。本核做 `loops(b)=ceil_div(validBlock(b),T)` 轮。第 `t` 轮的元素地址与有效长度如下。实现用足够宽的整数检查起点、乘积和类型转换，对 `N=0` 单独走相应规格的空张量路径。[UB 逐槽预算](mixed_precision_tile_alignment_budget.md)

```text
for 0 ≤ t < loops(b):
    tileStart = start(b) + t*T
    count = min(T, validBlock(b) - t*T)
```

整除时最后一轮的 `count=T`。用 `count` 限制计算与写回，物理搬运按所选接口的对齐和分配范围另行处理。GM 张量下标以元素计，裸字节指针才将偏移乘 `e`。[有效范围与尾段搬运](one_dimensional_coverage_and_tail_transfers.md)

取 `N=100000,e=2,G=4096 B,P_avail=40,A=512 B`。先得 `P=min(49,40)=40`、元素对齐粒度 256、`block=2560`、`Q=40`。取一个已通过容量核算的 `T=1024`，前 39 个核各按 `1024+1024+512` 处理。尾核从元素 99840 开始，一轮处理 160。核间的 160 和普通核最后一轮的 512 具有不同作用。

再取 `N=4096,P=3,e=2,A=512 B,T=1024`。前两核各分 1536 个元素，末核分 1024 个元素。总长整除 `T`，前两核仍各有 512 个元素的尾块。减小 `T` 会增加同一核的循环数。比较单双缓冲时同时计算新 tile 容量和各核循环数。只跑一轮的核没有下一轮输入可以预取。[原 fallback 字段与精度限制](elementwise_fallback_bytes_cores_and_precision_fields.md)
