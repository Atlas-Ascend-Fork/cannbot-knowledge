---
type: Guide
title: 混合精度 tile 的逐槽对齐预算
description: 从逐槽字节预算求单一 dtype 与混合 dtype 的可行块长，区分精度分支、有效尾长与物理行距。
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
created_at: '2026-11-26T06:39:58Z'
updated_at: '2026-11-28T01:13:56Z'
platforms:
- agnostic
---

# 混合精度 tile 的逐槽对齐预算

容量例使用显式给定的对齐和槽数；可跨平台复用的是逐个物理分配计费的方法。

按目标分支列出已分配的物理槽。设 `U` 为可用 UB 字节数，`reserve` 为尚未列入槽位的固定预留。对有效元素数 `T`，逐槽核算 `Σ align_up(bytes_i(T),a_i)+reserve≤U`。队列深度按实际物理份数计。多个逻辑视图共享同一空间时，要证明相关操作已经结束且 API 允许复用。[UB 分区与复制别名](../memory/ub_partition_byte_accounting_and_copy_aliases.md)

## 从字节得到可行块长

单一 dtype 下，若 `c>0` 个独立槽等长、每元素占 `e>0` 字节，所有槽按 `a>0` 字节对齐，`e` 整除 `a` 且 `U≥reserve`，最大容量为

```text
Tmax = floor((U-reserve)/(c*a)) * (a/e)
```

例如 `U=10000 B,reserve=0,c=3,e=4,a=32 B` 时，忽略对齐可得 833。每份 3332 B 实际占 3360 B，三份共 10080 B。改用 832 时三份共 9984 B。再将 `U` 改成 16 B，两个 FP16 槽各需对齐到 32 B，最小正块也放不下，需选可行分支。容量、预留和元素宽度均以字节表示时，直接相除即可。

若在 `c` 份输入或输出 dtype 槽之外，同时分配 `K` 份独立 FP32 中间槽，可用

```text
c*align_up(T*e,a) + K*align_up(T*4,a) + reserve ≤ U
tUpper = floor((U-reserve)/(c*e+4*K))
```

从未对齐上界向下选取合法粒度，代回逐槽预算。占用随 `T` 非减时也可二分。槽长、对齐、别名或 scratch 与实现不同，就按实际分配式求解。以 `U=10000 B,a=32 B`、两个 FP16 槽和一个 FP32 槽、零预留为例，`T=1248` 需 `2496+2496+4992=9984 B`。`T=1249` 的原始字节和为 9992 B，逐槽对齐后为 `2528+2528+5024=10080 B`。上界 `T=1250` 也需要 10080 B。

## 精度选择怎样改变容量

对 FP16/BF16 加减或含多次加减的链路，先确认中间值允许保留 FP32 到哪一步、最终如何转换。规格要求每步舍入时，应保留每个舍入点。单次加法最后转回低精度仍受输出可表示范围约束。乘除、近似函数及其他算子分别按其精度合同判断。`K` 来自所选 API、别名和同时存活的中间量。[API、舍入与索引边界](shape_tiling_api_precision_and_index_boundaries.md)

同样给 65536 B，`a=256 B`、零预留。两个 FP16 槽可容纳 16384 项，再加一个独立 FP32 槽后上限为 8192 项。队列增至双槽时，只给确实新增的物理槽计费，然后比较循环数和可重叠的搬运。[核间覆盖与核内尾块](elementwise_core_ranges_and_ub_tile_tails.md)

若改为 `U=4096 B,a=64 B`，仍使用两个 FP16 槽、一个 FP32 槽，最大块长为 512。逻辑行宽 513、行距 544 个元素的第 `r` 行从 `544*r` 开始，末块从 `544*r+512` 开始，仅 1 个有效元素。搬运使用的物理跨度和计算使用的有效长度分别核对。[物理槽与 DMA 范围](shape_tile_resource_lifetime_and_dma.md)
