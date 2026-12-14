---
type: Guide
title: 广播参数驻留与非连续访存的分块
description: 计算广播参数按行或按核读取的字节数，并按置换、邻域、分桶、冲突写及量化统计域确定合法分工。
tags:
- task.design
- topic.implementation.tiling
- topic.data_movement.layout_transform
- topic.memory
status: draft
sources:
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/fc33fed50c87891c5115af1314e7b0a83067d708/skills/ascend-op-workflow/references/tiling/operator-patterns.md
  role: primary
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/e5e95d15403190acff21cd092e65c2b0f75f661f/skills/ascend-op-workflow/references/tiling-knowledge/common/operator-patterns.md
  role: supporting
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/e5e95d15403190acff21cd092e65c2b0f75f661f/skills/ascend-op-workflow/references/tiling-knowledge/elewise/patterns.md
  role: supporting
created_at: '2026-11-27T01:50:05Z'
updated_at: '2026-11-28T01:13:56Z'
platforms: []
---

# 广播参数驻留与非连续访存的分块

## 广播参数驻留在哪一层

对 Add、Mul 等输入先从右对齐维度，逐轴检查兼容性。由一个输出坐标分别求各输入地址。被扩展的输入轴取固定坐标，其他轴使用自己的真实 stride。按连续内层分块、多行共享一份短参数、每核整行参数驻留，得到的源地址及工作集各有差异。多维广播的合轴条件和 GM、UB 两种展开路径见[广播坐标与展开阶段](broadcast_coordinates_and_expansion_stage.md)。

例如矩阵 `x[2048,4096]` 与 FP16 行参数 `b[4096]` 对应列相加。`b` 在行轴广播，每个列索引在 `b` 中有自己的元素。每次整行加载 `4096×2=8192 B`。若每个输出行重载一遍，单看参数读取的请求载荷为 `2048×8192=16,777,216 B`。若 `P` 个非空核各自只加载一次整行并留到本核最后一行，参数载荷是 `P×8192 B`，每个核需一直预留至少 8192 B 并按槽对齐。这两个数均未计入矩阵、输出或缓存效应。列分核只加载自己负责的参数片。参数挤占 UB 后，矩阵 tile 或行组可能变小。[逐行广播的成本与依赖](../vector/row_broadcast_cost_and_read_after_write.md)

当合同实际为 `y=x+alpha*b`，`alpha` 的 dtype、乘法位置和中间舍入也需一并核对。例如 `x=1,b=3,alpha=2` 时输出为 7，普通 Add 会给出 4。若使用原地 Axpy，只有目标缓冲已经含有 `x` 且旧值不再需要时，才能直接在该缓冲更新。广播改变地址复用，参数与两路计算的对应保持原合同。[标量参数与 Axpy 的原地语义](../vector/vector_predicates_scalar_math_and_axpy_mutation.md)

## 在哪一个坐标域分工

| 访问模式 | 需要证明的映射或依赖 | 可比较的方案与相应成本 |
|---|---|---|
| Permute / Transpose | 由输出的轴置换恢复输入坐标。输入连续轴和输出连续轴各自确定，尾块按实际行距读写。 | 把两个交换轴放进局部二维 tile，比较碎片搬运、UB 重排和暂存。若某路径额外将整个中间结果写 GM 后重读，再计这一次完整写与读。[转置的实际 stride 与 tile 容量](../layouts/transpose_nlast_loop_strides_and_physical_tile_capacity.md) |
| 插值 / 邻域采样 | 每个输出有确定写者，由其坐标和边界模式取合法邻居及权重。连续输出可能映到相距很远的输入。 | 比较相邻输出复用坐标、权重和输入行与逐点 Gather。缓存与预计算需计入生成、装载和跨 tile 重读。[采样坐标与有效值](../nearest_resize_native_value_gather_and_coordinate_contract.md) |
| Histc / 桶统计 | 固定桶区间、端点、越界值与异常值的原定义，每个输入对相应桶的贡献有唯一归属。 | 对 `N` 个元素逐桶重扫可能做 `N*bins` 次比较。也可各输入片建立局部桶，再合并各桶计数。只依赖输入片和全局取值域的掩码可按片复用，桶边界测试仍随桶变化。预算须包含逐核计数、合并流量与对应整数宽度。 |
| Scatter / 冲突写 | 重复索引可能由不同核同时命中。先固定赋值、累加、重复顺序和确定性约定。 | 按输出分区取得唯一写入权，或按输入切分后合法归并。若使用支持的原子操作，也须符合该算子的顺序约定。按索引排序需携带原位置，跨核同键的段还需交接。[按索引分组的排列与所有权](../sorting/grouped_index_updates_and_permutation.md) |

### 选择会改变工作量的例子

- **桶统计。** 对 `N=4096,bins=64`，每桶扫完整输入的候选执行 `262144` 个元素与桶边界的检查。若每个有效元素能直接定位桶，8 个核各发一组 64 个 int32 计数，需要 2048 B 紧凑 partial 槽。每槽写一次再读一次时，partial 的有效流量为 4096 B，另计初始化、计数更新冲突、同步及输入输出。直接定位必须先核边界。均匀桶中区间端点 `x==hi` 是否放到最后一桶须由原定义确认，用 `lo`、`hi`、桶分界两侧及空桶核对。若做总量守恒检查，计数和应等于原合同认定有效的输入数。
- **插值。** 一维线性半像素模式若定义 `s=(o+0.5)*I/O-0.5`，把 2 项放大到 4 项时 `o=1` 得 `s=0.25`，应读取索引 0 和 1，权重是 0.75 和 0.25。第二个轴或多个通道若共享同一坐标映射，可比较复用坐标表与即时计算。输入两端仍按原边界模式处理，切换 `align_corners`、scale 参数或模式时原表不能直接沿用。
- **冲突写。** 若赋值语义规定后写覆盖，两次按输入顺序对同一索引写 2、5 时结果是 5。按键分组时须携带输入位置选最后一项；累加语义才归并这两次贡献。验证重复键放在分片边界，跨核错误在单核无冲突样例中不易出现。若计划把读地址交给 Gather，局部逐项地址以该重载的字节合同表示。[API 单位与边界用例](shape_tiling_api_precision_and_index_boundaries.md)

## 量化与置换组合时保留统计组

对称 INT8 的一个逐行合同输出 `q` 和 `scale`。令 `amax=max(abs(x_i))` 在整行完成，再按 `scale=max(amax/127,1e-10)`、`q_i=clamp(round(x_i/scale),-128,127)` 生成结果。舍入并列规则、特殊值、输出 dtype 和打包均由实际合同指定。复用一份驻留的行可以只读一遍 GM，但要先完成统计，再遍历驻留数据执行量化。若行被分段且数据已释放，第二阶段需重读或重算，并将每行一份的 scale 输出计入流量。[量化舍入与中间类型](../precision/dynamic_quant_cast_paths_and_rounding_counterexamples.md)

按组量化时，对每个逻辑组分别归约，定位对应 scale 和输出打包位置。单个 tile 可以截在组中，但必须归并完本组所有部分统计后才量化，不能把邻组的值并入同一个最大值。与 Permute 融合时，先将组坐标映回输入，再决定连续搬运的范围。带 `smooth_scales`、`group_index` 或其他输出类型的变体各自保留其定义。配对型融合的读地址见[SwiGLU 与旋转的配对坐标](swiglu_nonlast_axis_pair_offsets.md)。
