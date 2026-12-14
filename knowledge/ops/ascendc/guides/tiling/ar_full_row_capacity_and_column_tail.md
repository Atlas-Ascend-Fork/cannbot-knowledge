---
type: Guide
title: 末轴归约的整行容量与分段尾长
description: 分别求整行与分段路径的物理容量，按有效长度归约，检查跨段统计及 GM 输出。
tags:
- task.design
- topic.implementation.tiling
- topic.compute.reduction
- topic.memory
status: stable
sources:
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/e5e95d15403190acff21cd092e65c2b0f75f661f/skills/ascend-op-workflow/references/tiling-knowledge/reduction/ar-fullload.md
  role: primary
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/e5e95d15403190acff21cd092e65c2b0f75f661f/skills/ascend-op-workflow/references/tiling-knowledge/reduction/ar-colsplit.md
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/a7893e5a0bc2712c0f60c5242ecc0e9480347bfc/skills/ascend-op-workflow/references/tiling/reduction-budget.md
created_at: '2026-11-26T06:39:58Z'
updated_at: '2026-11-28T01:13:56Z'
platforms:
- agnostic
---

# 末轴归约的整行容量与分段尾长

下式描述指定槽布局下的容量与有效长度。实际 UB 额度、对齐和可用的归约重载须由目标实现给出。

连续末轴归约（AR）中，设行宽为 `R`、可用 UB 为 `U`。固定预留、输出、统计与固定 scratch 合计 `F` 字节。`c>0` 个同时存活的列槽都按 `a>0` 字节对齐，每元素 `e>0` 字节。若 `U≥F` 且 `a` 是 `e` 的整数倍，整行可加载的边界为

```text
c * align_up(R*e, a) + F <= U
R_max = floor((U-F)/(c*a)) * (a/e)
```

`R>R_max>0` 时，可在同一核沿 R 分片，先合并足够恢复整行归约的状态，再生成依赖最终统计的输出。若块长为 `T`，片数为 `ceil_div(R,T)`，处理有效范围 `[start,min(start+T,R))`。当 `R_max=0` 时需更换分配方式。scratch 随形状变化、槽位宽度不同时，用完整占用式重新求解。[随行数变化的 Softmax 临时区实例](../reductions/softmax_ar_full_load_binary_scratch_scales_with_rows.md)

两个合成例均取 `U=100000 B,a=32 B,c=2`。`F=5288 B,e=2` 时最多 23664 个元素，占 99944 B。再加一个达到 100008 B。`F=5192 B,e=4` 时最多 11848 个元素，占 99976 B。下一对齐档 11856 占 100040 B。取 `R=50000,T=11848`，共 5 片，末片 2608 个有效元素。

把逻辑长度换算成 DMA 字段前，核对该字段的单位和位宽。若字段确为 16 位无符号字节数，`32768×2=65536` 已超出表示范围。以块计数的字段按对应 API 单位换算。

## 从整行切到核内 SplitD

整行预算以一个任务的完整归约域为单位。若含等长的 FP32 转换槽、逐行统计或随 R 变化的临时区，直接验证 `sum(c_i*align_up(bytes_i(R),a_i)) + fixed <= U`。输出需要独立 GM 张量时，标量输出槽也占空间。全载和 Col-Split 分别按各自的队列深度、常驻项和 API 的实际 scratch 求解。[缓冲容量公式与分支边界](buffer_capacity_formulas_and_branch_boundaries.md)

在上面的 FP32 分段例中，固定项为预留 1000 B、统计 128 B、scratch 4000 B 和两个独立标量槽各 32 B。扣除后 `B=94808 B`。固定项成立、`a%e=0` 时取 `C=min(R,floor(B/(c*a))*(a/e))`。当 `C>0`，第 `k` 段从 `k*C` 起读 `min(C,R-k*C)` 个元素。若 `C=R` 且 R 未对齐，分配仍按对齐后的字节数。对其他分配方案要另行求解。

| 地址或操作 | 使用的长度 |
| --- | --- |
| 紧凑 GM 中的第 `m` 行、第 `k` 段 | 元素起点 `m*R+k*C`。按该段有效长度搬运，再换算为目标 API 要求的单位。对跨步视图改用真实 stride。 |
| UB 单行槽 | 每装入新行或新片，归约从当前槽起点开始。多行共同驻留时，才按槽内行号乘对齐行距取行。 |
| Reduce / Merge | Level 2 归约接收本段有效元素数。Sum 合并段和，Max 合并段极值；按原合同处理初值、NaN、并列及加法次序。与索引配套时将局部下标换成全行坐标。 |
| 写回 | 最后一段合并完成，每行唯一写者发布实际 GM 结果。Norm / Softmax 继续保留完整统计，依次生成所有有效列的输出及合同指定的统计张量。 |

用长度为 `C+1` 的全负数行检查末片。若尾片补零后将对齐长度交给 Max，零会覆盖真实最大值。只装一个行槽时，可用第二行的输入检查误用全局行号寻址。Softmax 两段各自归一化后直接拼接，两个段各自的概率和都是 1；应先合并全行 max 和归一化因子。局部状态与归并方式见[流式统计与跨组归并](../reductions/streaming_statistics_and_group_merge.md)。

同一核将 R 切成 5 片时仍由它负责该行，独立行任务数保持不变。若少数重行需要沿 R 并行，另行分配并发布各核 partial。[跨核归约的槽距与交接](group_reduce_partial_slots_and_publication.md)
