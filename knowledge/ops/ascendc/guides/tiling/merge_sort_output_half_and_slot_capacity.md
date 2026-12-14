---
type: Guide
title: 多路归并的 TopK 有效长度与固定槽边界
description: 计算短路和空路的 TopK 写出长度，核对工作区槽的有效负载与物理搬运边界。
tags:
- task.design
- topic.compute.ordering
- topic.memory
status: draft
sources:
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/e5e95d15403190acff21cd092e65c2b0f75f661f/skills/ascend-op-workflow/references/tiling-knowledge/sort/merge-boundaries.md
  role: primary
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/fc33fed50c87891c5115af1314e7b0a83067d708/skills/ascend-op-workflow/references/tiling/api-precision.md
  role: supporting
created_at: '2026-11-26T06:39:58Z'
updated_at: '2026-11-28T01:13:56Z'
platforms: []
---

# 多路归并的 TopK 有效长度与固定槽边界

## 每轮传递哪些有序段

每个有序段记录所在 workspace 半区、物理起点和已发布的有效长度。若每组尽量取满 `w≥2` 段，只有末组允许不足，从 `n>0` 段开始，一轮剩 `ceil_div(n,w)` 段。若只约定每组至多 `w` 段，该式给出下界。例如四路模式下，将 4 段按两组各 2 段归并，会留下 2 段。

最终半区由实际完成轮数和落单段转交方式决定。两核完成轮数不同的算例、半区交接和固定槽距公式见[分层归并与工作区交接](../sorting/hierarchical_merge_and_workspace_handoff.md)。读方开始前确认生产完成，复用原半区前确认相关读方已消费。参与同一全局屏障的核按同一轮序到达，空任务核跳过数据访问，最终仅 Core 0 写出时仍按屏障协议参与。

## TopK 的短路、空路与写入长度

设目标需要 `K>0` 项，且每个输入段都已按**同一个全序**排序。该顺序包含升降序、并列值的原始索引或稳定规则，以及算子对 NaN 等特殊值的规定。此时每路前 `min(K,L_i)` 项能覆盖该路可能进入全局前 K 的候选，`L_i` 为实际有效段长。每轮按已产生的数据推导

```text
in_i = min(K, L_i)           缺席的路取 0
total = Σ in_i
outLen = min(K, total)
discardable = total - outLen
```

`discardable` 表示按当前顺序本轮可以舍去的候选数。具体归并 API 的停止阈值、消耗量、单位及尾轮写出按实际重载解释。比如 `K=4`，四路实长 `[5,2,0,1]` 只供给 `[4,2,0,1]` 项。本轮在 7 项候选中写出 4 项，输出段长度更新为 4。若另一路随后送来更优的 4 项，它们仍可替换上轮全部候选，因此要完成所有相关分区的归并。规格中的去重、过滤或次级排序键若改变候选资格，须重证这一裁剪。`K=0` 和超出输入长度的行为按算子规格处理。[TopK 裁剪与排序字段](../sorting/topk_pruning_order_and_sort_field_contracts.md) [每路消耗量与 proposal 单位](../sorting/merge_state_and_proposal_units.md)

## 固定槽保护有效负载与物理搬运

用[原固定槽公式](../sorting/hierarchical_merge_and_workspace_handoff.md)求物理槽距 `coreStride`，再核对有效负载。以 `P_slots=2,E_cap=63,proposalBytes=8,a=32` 为例，负载容量 504 B，槽距 512 B，两半区共 2048 B。槽内偏移 504 处虽有 8 B 物理填充，已经放不下一个有效 proposal，写入 16 B 则会跨槽。有效项满足 `offset+validBytes≤E_cap*proposalBytes`。若 DMA 补齐传输，还须验证 `offset+transferBytes≤coreStride`，并确认补齐写入不会覆盖槽内仍有用途的其他段。实现先验证偏移非负且落在对应容量内，再用剩余容量比较，避免加法溢出。变长布局使用每路实际起点与容量。

核内 tile 排序另按同时分配的输入、转换、索引、proposal、API scratch 及物理份数逐槽对齐，`tileSize=4096` 只适用于算例。输入已是 FP32 时，只有目标 API 可直接接受对应布局、类型和重叠关系，旧值寿命也允许，才可省下转换槽。提取后的 value/index 各自保留规格要求的类型和索引表示。[API 精度与索引边界](shape_tiling_api_precision_and_index_boundaries.md)
