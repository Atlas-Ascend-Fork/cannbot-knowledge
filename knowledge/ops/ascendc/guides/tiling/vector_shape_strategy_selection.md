---
type: Guide
title: 按语义轴、独立任务与工作集选择 Vector 分块
description: 从算子依赖和实际 shape 筛选可行分块，对比核间任务、核内循环和额外数据流。
tags:
- task.implementation
- topic.implementation.tiling
status: stable
sources:
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/a7893e5a0bc2712c0f60c5242ecc0e9480347bfc/skills/ascend-op-workflow/references/tiling/vector-recipes.md
  role: primary
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/a7893e5a0bc2712c0f60c5242ecc0e9480347bfc/skills/ascend-op-workflow/references/tiling/inference-routes.md
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/e5e95d15403190acff21cd092e65c2b0f75f661f/skills/ascend-op-workflow/references/tiling-knowledge/common/shape-selection.md
created_at: '2026-11-27T01:50:13Z'
updated_at: '2026-11-28T01:13:56Z'
platforms:
- agnostic
---

# 按语义轴、独立任务与工作集选择 Vector 分块

这里按数据依赖比较可行分工。执行单元数、容量和代价由目标平台与当前工作集给出。

先从运算定义标出独立域、归约／扫描轴、输入配对、实际 stride 和输出写者。按布局、shape、dtype 和平台筛可行候选。把阶段工作集、数据搬运和有效任务数带入比较。示例给出推导起点，切换点取决于实际平台与测量。Cube 或混合流水的候选沿其家族指南分析。

| 家族与依赖 | 候选 | 适用条件和拒绝例 |
| --- | --- | --- |
| 独立逐元素 | 连续展平、整块或核内循环 | 相同语义与连续布局可展平。广播坐标、跨元素依赖或配对约束存在时，先证明变换保留它们。小输入 `[1,256]` 可比少核，大连续输入 `[4096,4096]` 先比连续分块。 |
| 广播 | 行组复用、小轴驻留或独立二维 tile | `[2048,4096] × [4096]` 的 FP16 参数每次装载一份 8192 B。按核驻留、按 tile 重载的 GM 流量不同。列切分改变参数片段与驻留范围，须重算。 |
| RoPE、SwiGLU 配对 | 按 token/head 分核或独立行列 tile | RoPE 保留相邻偶奇或前后半区配对。SwiGLU `[1024,2,11008]` 的列 tile 同时取两路对应特征。跨配对边界的连续切分可能得到合法地址却算错结果。 |
| 末轴归约与归一化 | Full-load、Merge-row、核内 Split-R、跨核 Split-R | 长行超预算可在核内分段汇总，再按完整统计输出。少行且行很长时评估跨核 partial，计入工作区、合并和同步。短行过度合组会减少可分发任务。 |
| 非末轴归约 | 连续内层列组、核内分段或局部转置 | `[32,1024,128]` 沿中间轴归约可沿最后一维分独立列组。转置候选须计入转置、padding、搬运和额外暂存，不能仅比转置后计算。 |
| 动态量化 | 保持统计组，再合组、全载或两阶段分段 | per-token/per-group 的统计和 scale 写出边界不能重划。长行跨核分段须先合并全组 `amax` 再量化，另核舍入和打包。 |
| 索引访问、冲突更新与直方图 | 按独立输出行、窗口或桶切分；有交叉时做局部累积再合并 | Gather 分离离散地址和连续宽行的搬运。Scatter 先看重复索引与写入顺序合同。Histc 计逐桶重扫的输入遍数或局部桶的合并开销。插值只在映射和边界条件成立时复用坐标权重或输入行。 |
| Transpose、KV 重排 | 局部满载、二维 tile 和有效长度分派 | `[128,128]` 局部块是否可满载取决于两侧布局和临时量。整张 `[4096,4096]` 要核二维尾部。分页 KV 还要保持 page/slot 映射。 |
| 排序与选择 | 全载、合行或分段 TopK 后全局归并 | `[2048,256]` 每行选 8 与 `[4,131072]` 词表选 K 的工作集不同。TopP 还依赖全域概率和累计阈值。MoE 保留分组、归一化和并列规则。 |
| 扫描 | 独立序列分派，时间轴核内分块或全局前缀传播 | `[T,H,D]=[4096,16,128]` 的全局 Cumsum 需要给每段正确的 carry。合同定义块内重置时不能传播这份前缀。 |

**用同元素数区分分核方案。** 对 `[103,38]` 的 RoPE，若每个 token 保有自己的完整旋转对，5 核可分独立 token。全局每 8 个成组，有 13 组，末组 7 个。先按 21 个 token 的跨度分给 5 核，则各核为 21、21、21、21、19 个，核内最后一组分别为 5、5、5、5、3 个。同为 3914 个 FP16 元素的 `[1,3914]` RMSNorm 只有一个归约域。可在一核内处理全行；若按列分给多核，先合并所有有效片的平方和，用真实行宽计算同一个归一化因子，再写各片输出。[配对地址](swiglu_nonlast_axis_pair_offsets.md) · [跨核部分统计](group_reduce_partial_slots_and_publication.md)

## 算有效任务，再比候选

令 `M` 为独立行数，`N` 为行宽，`P` 为该路线可用的执行单元数，`Q` 为合法可分派任务。全局 Merge-row 的 `Q=ceil(M/B_M)`。先按核分行时，应按本核有效行组核算，见[原 Merge-row 分发与尾组](adaptive_capacity_and_multirow_budget.md)。独立矩形 tile 的 `Q=ceil(M/B_M)·ceil(N/B_N)`，要求各 tile 能独立产生输出或拥有所需完整语义域。核内将 `R` 分成 `S` 块仍只有 `M` 个行任务。跨核拆 `R` 可产生约 `M·S` 个局部任务，最终输出另有合并成本。

- **单 token 反例。** RoPE `[1,64,128]` 在 head 独立的布局下可形成 64 个任务。整行 RMSNorm `[1,8192]` 虽有相同元素数，却只有一个归约域。优先比较单核／少核与确实能分段合并的跨核方案，避免用元素总数估核数。
- **Prefill 与 decode。** RMSNorm `[2048,4096]` 先按行并行，算完整融合工作集后再决定是否合组。大词表 Softmax `[1,131072]` 应对比核内和跨核 Split-R 的端到端代价；`[128,131072]` 已有 128 个独立行任务。跨段 Softmax 用[现有状态合并公式](../attention/online_softmax_state_and_partition_merge.md)，输出遍数见[独立概率输出的存储路线](../reductions/softmax_storage_and_input_passes.md)。
- **不均匀长度。** `[64,L_i]`、`L_i=128…8192` 时，只有能跳过无效区且并行差异足以覆盖额外负担，长度分桶才值得尝试。计入分桶、重排、反排和启动，统计域仍按原行。
- **L2 外层分块。** 对多遍读取尝试将重读限制在一批任务内，计竞争后的容量、额外循环和拖尾。一次性读取或仅 cache-line 对齐无法证明复用。
- **单双缓冲。** 每核只有一轮时通常没有跨 tile 重叠。由[公共容量与流水约束](shape_tile_resource_lifetime_and_dma.md)重算切换后的 tile、任务和实际流水；用测量结果确认。

将采用的独立域、tile 形状、有效任务和主要额外流量写到原设计。未采用的可行候选保留足以解释取舍的形状或成本条件。技术实现和验证可沿[分块目录](index.md)选读家族专卡。

## 按算子家族和执行策略查阅

以语义轴、独立输出域、布局、dtype 和目标架构识别算子家族。再沿真正使用的执行策略读相应正文。融合、多阶段和不规则任务可跨行查阅。

| 算子家族 | 按实际执行策略选读 |
|---|---|
| 逐元素、激活、门控、旋转编码 | 连续独立任务读[分核与有效尾长](elementwise_core_ranges_and_ub_tile_tails.md)。双半轴门控读[SwiGLU 非末轴配对](swiglu_nonlast_axis_pair_offsets.md)。旋转编码先确认配对与布局，再决定可分发的独立域。 |
| 广播、索引、重排、稀疏访问 | 读[广播复用与不规则访问](broadcast_reuse_and_irregular_access.md)及[布局指南](../layouts/index.md)。根据实际 stride、索引宽度、冲突语义与连续区间选择搬运、Gather 或分组；原家族空间约束仍适用。 |
| 归约、扫描、统计、归一化 | 先读[归约指南](../reductions/index.md)，区别独立行、跨片状态和有序前缀。末轴读[整行与列分段](ar_full_row_capacity_and_column_tail.md)，短行合并读[分发与尾组](adaptive_capacity_and_multirow_budget.md)和[统计槽打包](merge_row_partition_and_tail_groups.md)。中间轴读[保留列组](ara_column_tile_tasks_and_strides.md)，跨核合并读[部分状态与发布](group_reduce_partial_slots_and_publication.md)。融合、长行两遍及按行量化另读[驻留、重读与重算](add_rmsnorm_resident_recompute_traffic.md)。 |
| 池化、卷积与滑窗 | 先确认窗口依赖、边界与 halo。池化读[池化指南](../pooling/index.md)，膨胀窗口另读[采样重叠](../pooling/split_c_split_w_multi_w_capacity_contract.md)与[输入覆盖和打包](pooling_dilation_window_reuse_bound.md)。卷积可读[空间分核与分层资源预算](convolution_spatial_and_reduction_partition.md)。 |
| 排序、TopK 与分段合并 | 读[排序指南](../sorting/index.md)。分段归并读[半区交接](../sorting/hierarchical_merge_and_workspace_handoff.md)和[TopK 有效长度与槽边界](merge_sort_output_half_and_slot_capacity.md)。语义允许且任务充分时可用局部筛选，为各 run 保留有效长度、偏移与结果归属。 |
| Matmul、Attention、MoE 与混合流水 | 从[矩阵乘](../matmul/index.md)、[注意力](../attention/index.md)、[专家混合](../moe/index.md)选原家族方案。独立核任务、跨片状态与多阶段缓冲仍分别核对，Vector 示例的布局与资源公式只适用于满足其前提的阶段。 |

跨家族公共检查沿实际风险引用一次。[资源生命周期与搬运](shape_tile_resource_lifetime_and_dma.md)给出物理槽复用、有效区间和队列预算，[混合精度逐槽预算](mixed_precision_tile_alignment_budget.md)细化不同 dtype 的对齐，[运行时成本与计时范围](shape_tiling_costs_and_runtime_scopes.md)比较重读、重排、同步和端到端开销，[API 精度与索引边界](shape_tiling_api_precision_and_index_boundaries.md)记录转换、别名、范围及版本条件。核对实现先例时可读[固定版本源码观察](vector_shape_tiling_source_observations.md)。

把读过并用于判断的正文、当前 shape 代入的公式或适用条件、被排除的方案及原因写入原设计。按原设计字段交接 Host 与 Kernel，在原精度和性能验证中覆盖实际生效的分支、整块和尾块。没有合适条目时从[AscendC 指南总目录](../index.md)继续查阅家族和平台约束，并在原设计中留下推导依据。
