---
type: Guide
title: AddRmsNorm 第二遍的驻留、重读与重算
description: 按完整统计域、输出合同与真实架构核算 AddRmsNorm 的驻留、重读、重算和 tilingKey 分支。
tags:
- task.design
- topic.implementation.tiling
- topic.memory
- topic.precision
status: draft
sources:
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/a7893e5a0bc2712c0f60c5242ecc0e9480347bfc/skills/ascend-op-workflow/references/tiling/norm-fusion.md
  role: primary
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/e5e95d15403190acff21cd092e65c2b0f75f661f/skills/ascend-op-workflow/references/tiling-knowledge/reduction/norm-fusion.md
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/a7893e5a0bc2712c0f60c5242ecc0e9480347bfc/skills/ascend-op-workflow/references/tiling/add-rmsnorm-keys.md
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/e5e95d15403190acff21cd092e65c2b0f75f661f/skills/ascend-op-workflow/references/tiling-knowledge/inference/add-rmsnorm-keys.md
- resource: https://github.com/hicann/ops-nn/blob/3c2efd058b5a9d4a0971a6ff6a823dc6d402cfa5/norm/add_rms_norm/op_host/add_rms_norm_tiling_arch35.cpp
- resource: https://github.com/hicann/ops-nn/blob/2db344479e40b53ec907ee7c39debc8534f79971/norm/add_rms_norm/op_host/add_rms_norm_tiling_arch35.cpp
- resource: https://github.com/hicann/ops-nn/blob/2db344479e40b53ec907ee7c39debc8534f79971/norm/add_rms_norm/op_kernel/add_rms_norm_apt.cpp
created_at: '2026-11-26T06:39:57Z'
updated_at: '2026-11-28T01:13:56Z'
platforms: []
---

# AddRmsNorm 第二遍的驻留、重读与重算

令 `z=x+residual`，行宽为 `R>0`。按算子规定的计算精度求完整行的 `rstd=1/sqrt(sum(z²)/R+eps)`，再用 `z`、`rstd` 和 gamma 生成 `y`。若合同还返回 `z`，应分别确定统计使用的精度和对外写回的精度。

## 统计完成与输出完成

先按接口确定被归约的轴、分组、epsilon 的位置、累加 dtype，以及需要发布的行统计。RMSNorm 合并每片平方和并除以有效 `R`；LayerNorm 还需完整均值和中心化方差，可按合同合并 `(count,mean,M2)`，再计算 `(z-mean)*rsqrt(var+eps)`。例如行内全为 2、gamma 为 1、beta 为 0，LayerNorm 的输出是 0，RMSNorm 的输出是 `2/sqrt(4+eps)`。Softmax 的局部最大值 `m_s` 与以它为基准的指数和 `l_s` 则须合成 `m=max(m_s)`、`l=sum(l_s*exp(m_s-m))`，掩码及全无效行按算子定义处理。[分片统计与 Welford 状态](../reductions/streaming_statistics_and_group_merge.md)

一遍扫描可得到最终统计量。每个元素的输出还依赖该统计量及该位置的输入，所以下一遍要逐段映射回原坐标。若合同同时给出 `y[M,R]`、残差和 `z[M,R]` 和 `rstd[M]`，分别指定两份向量输出的写入区间和每行统计的唯一写者。尾段按有效元素求和，使用真实 `R` 作均值分母；附加物理填充留在统计域外。量化融合还须保留各组自身的尺度与输出坐标。[Norm 融合与舍入边界](../vector/norm_fusion_affine_rounding_and_pipeline_limits.md)

## 第二遍的代价

| 统计结束时的可用数据 | 第二遍的额外代价 |
| --- | --- |
| `z` 整行留在 UB | 直接消费 `z`，同时计入整行槽位、统计和输出的峰值。 |
| 合同输出已写回 `z` | 存储值具有合同所需精度时，增加一次 `z` 的 GM 读取。若必须另存高精度工作区，单独计它的一写一读。 |
| 第二遍重算 `z` | 若所需的 `x` 与 residual 仍在 UB，额外输入 GM 读取为零，代价是保留两输入和重新相加。已释放的输入段按实际长度从 GM 重读。两遍使用相同的 dtype、舍入点和有效输入。 |

以 `R=1024` 为例，只计算 `x`、residual、合同输出 `z` 和 `y` 四个 FP16 张量，各 2048 B。留 `z` 与保留两输入后重算的有效 GM 字节均为 **8192 B**。重读合同 `z` 为 **10240 B**，两输入都重读为 **12288 B**。若另有整行 FP32 工作区，一写一读再加 8192 B。gamma、统计输出、对齐和真实内存事务另计。

UB 也要按同时存活的物理槽计。FP16 `x`、residual、FP32 `z`、FP16 `y` 各一槽同时存活时，有效数据共 10240 B。仅将 `x` 改为双槽即为 12288 B。改为每块 256 个元素时，四个张量各一槽合计 2560 B；仅将 `x` 加倍则为 3072 B。跨块统计和对齐还需另加。整行仅在一个核内分片时，核间任务数仍为 1。跨核分片需安排局部统计的合并。

舍入反例取 `x=1`、`residual=2⁻¹¹`。FP32 和为 `1+2⁻¹¹`，写回 FP16 时最近偶数舍入得到 `1`。若统计使用前者，第二遍读回后者就改变了输入。用这个边界分别检查 `y` 和合同输出 `z`。

将同一工作集推广到实际形状时，对每份输入、中间量和输出分别取 `copies_i*align_up(tileElems_i*elemBytes_i,a_i)`，再加 gamma/beta/scale 的真实驻留空间、跨阶段统计和各 API scratch。只在实际共用物理内存且末次消费先于下一次写入时才按阶段取峰值。多行并行时逐行项随行组扩大，常驻参数只分配一次，其 GM 搬入次数随每核、每 tile 或每行的加载策略而变。[多行合并的预算和交接](merge_row_partition_and_tail_groups.md)

## 两个架构样本的实际分支

| 原资料里的路径 | 触发条件、第二遍的数据来源 |
| --- | --- |
| 非 A5，NORMAL / SINGLE_N | NORMAL 按行批处理完整工作集；整行可驻留且每核至多一行时，SINGLE_N 的实现精简单行循环与双缓冲。 |
| 非 A5，MERGE_N / MULTI_N | MERGE_N 在每核多行且行短时合并，笔记描述 `D<2000`、每轮约四至五行；MULTI_N 在前序条件未命中、FP16 且行对齐时组织多行。两条数字条件限于原实现，原笔记对 MULTI_N 性能动机只给出推测。 |
| 非 A5，SPLIT_D | 核间按行分，核内分 D。该样本首遍统计并写合同残差和，第二遍读回这份和以生成 y；该存储精度须与第二遍的数据合同吻合。 |
| A5 / arch35，RegBase 全载 | 完整工作集可驻留且归约实现支持行长时，通过 `rowFactor`、实际每核行数及尾部循环覆盖不同形状。Host 的 `TilingAddRmsNormRegbase`、`ComputeTotalBufSize` 依据融合输入、输出及临时区选参数。 |
| A5 / arch35，SPLIT_D | 全载条件不成立时核内分 D，`ubFactor` / `ubLoop` 描述片长与循环。原笔记记录首遍统计，第二遍重读两个输入、重新相加并产生残差和与 y。 |

原资料固定的 arch35 Host 在第 36–37 行定义 `MODE_NORMAL=1000` 与 `MODE_SPLIT_D=2000`。前者在 `rowFactor>=1` 时写入整行 tilingData，并把批量行数限制为本核分到的行数。后者使用不同的 tilingData，`ubFactor` 和 `ubLoop` 分别通过倍增和容量或长度条件计算。消费者若把 `ubLoop` 直接当成任意片宽下的向上取整片数，会改变循环合同。[原笔记的架构对照](https://github.com/grandolantow/operator-shape-derivation/blob/e5e95d15403190acff21cd092e65c2b0f75f661f/skills/ascend-op-workflow/references/tiling-knowledge/inference/add-rmsnorm-keys.md) · [原资料的 Host 对象](https://github.com/hicann/ops-nn/blob/3c2efd058b5a9d4a0971a6ff6a823dc6d402cfa5/norm/add_rms_norm/op_host/add_rms_norm_tiling_arch35.cpp)

另在固定提交 `2db34447` 的同一份代码树中，可对照两个完整绑定。Host 选择 1000 并序列化 `AddRMSNormRegbaseRFullLoadTilingData`，Device 按该结构解包并进入 `KernelAddRmsNormRegBase`；Host 选择 2000 并序列化 `AddRMSNormRegbaseTilingData`，Device 进入 `KernelAddRmsNormRegBaseSplitD`。这两对映射只代表该版本的对应条目。迁移时记录目标 SoC、实际注册路径、双方 key、结构和编译变体。批量行数通常可以作为参数传递，改变统计合并协议则需重新核对 Host 和 Device 的实现。[同版本 Host](https://github.com/hicann/ops-nn/blob/2db344479e40b53ec907ee7c39debc8534f79971/norm/add_rms_norm/op_host/add_rms_norm_tiling_arch35.cpp) · [同版本 Device](https://github.com/hicann/ops-nn/blob/2db344479e40b53ec907ee7c39debc8534f79971/norm/add_rms_norm/op_kernel/add_rms_norm_apt.cpp#L30-L58) · [归一化类型与分发合同](../registration/normalization_type_matrix_and_dispatch_boundaries.md)
