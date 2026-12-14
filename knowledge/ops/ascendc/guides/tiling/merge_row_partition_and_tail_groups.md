---
type: Guide
title: Merge-row 的统计槽与紧凑输出
description: 从实际行组核算统计槽、打包缓冲与 UB 上限，按有效尾长写回紧凑 GM 输出。
tags:
- task.design
- topic.implementation.tiling
- topic.memory
status: stable
sources:
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/a7893e5a0bc2712c0f60c5242ecc0e9480347bfc/skills/ascend-op-workflow/references/tiling/ar-merge-row.md
  role: primary
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/e5e95d15403190acff21cd092e65c2b0f75f661f/skills/ascend-op-workflow/references/tiling-knowledge/reduction/ar-merge-row.md
created_at: '2026-11-26T06:39:57Z'
updated_at: '2026-11-28T01:13:56Z'
platforms:
- agnostic
---

# Merge-row 的统计槽与紧凑输出

以下只使用给定的行分配、槽距和有效行数。真实 Reduce 重载的输出布局决定是否需要统计槽打包。

对形状 `[M,R]`，若归约轴连续、每行独立产生一个标量，可让一核一次处理 `b` 行。Host 选择先组行再分核或先分核再组行，具体分核公式与短尾组算例见[自适应容量分块与多行缓冲预算的 Merge-row 章节](adaptive_capacity_and_multirow_budget.md)。按该分法取得每组第一行和有效行数 `valid`，用于归约与写回。以下取 `M,R,b>0`，空输入沿用算子合同。

## 容量与选型

逐行对齐输入并紧凑存放标量输出时，沿用原卡的输入行距 `I=align_up(R*e_in,a)` 和单输出槽 `O(b)=align_up(b*e_out,a)`。若归约结果有独立对齐槽，还要把统计槽和打包暂存计入峰值。以每组实际独立分配的 `c_in` 个输入槽、`c_out` 个紧凑输出槽为例，需满足 `c_in*b*I + stats(b) + c_out*O(b) + scratch(b) + reserve <= U`。统计槽、重排暂存与 API scratch 按实际物理份数和生命周期计费，随组内行数变化时逐候选代入。若无可行正组长，回到单行工作集重新选分支。

## 从对齐统计槽写到紧凑输出

| 时刻 | 有效范围和完成条件 |
| --- | --- |
| 搬入后 | 多行共用输入槽时，UB 的第 `r` 行起点为字节偏移 `r*I`，`I` 能被元素字节数整除时用元素偏移 `r*(I/e_in)`。搬入有效字节 `R*e_in`，每行调用归约的 count 为 `R`。尾组仅遍历 `valid` 行。 |
| 各行结果就绪后 | 若 Reduce 重载要求每个结果占一个对齐位置，统计槽中第 `r` 行的有效标量位于 `r*statStrideBytes`。等待该生产者按目标 SDK 的队列或事件语义完成，逐个取有效标量写到输出槽 `out[r]`。 |
| 打包完成后 | 输出队列交给搬出阶段，从该组第一行的 GM 输出位置写 `valid*e_out` 个字节。若目标搬运接口有对齐限制，用支持的尾部写法并检查相邻核的写区间，槽位释放须晚于末次消费。 |

沿用原卡的 96 行组，若归约结果各占一个 32 B 统计槽，统计区有 `96*32=3072 B`，两个紧凑 FP16 输出槽共 `2*96*2=384 B`。从统计区首地址连续复制 192 B 会夹入对齐空隙，并遗漏后部行。若按原例先分核再组行，末核只打包 5 个标量。逐行独立性可用相邻两行全为 1 和 7 的 Max 检查，预期对应位置分别为 1 和 7。

统计后还需输出整行的 Norm 要按每行 `R` 个输出、融合输入及参数重算组容量。[Norm 融合工作集](add_rmsnorm_resident_recompute_traffic.md) 单行工作集超出容量时可比较[核内列分段](ar_full_row_capacity_and_column_tail.md)。
