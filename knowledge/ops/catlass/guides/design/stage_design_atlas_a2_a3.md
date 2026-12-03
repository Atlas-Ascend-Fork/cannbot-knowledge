---
type: Guide
title: Atlas A2系列产品和Atlas A3系列产品 Stage 设计规则
description: Atlas A2系列产品和Atlas A3系列产品的独立 Stage、GM（用户 workspace）中转和流水规则。
tags:
- task.design
- topic.implementation.pipeline
status: stable
sources:
- resource: https://gitcode.com/cann/cannbot-skills/pull/1274
  role: primary
- resource: https://gitcode.com/cann/catlass/tree/0d78a73c192fc04741a4fd57c94080209424775c
  role: supporting
created_at: '2026-10-18T00:00:00Z'
updated_at: '2026-12-02T10:37:56Z'
platforms:
- a2
- a3
verified:
- by: process:architecture-separation-source-check
  at: '2026-10-18T00:00:00Z'
---
# Atlas A2系列产品和Atlas A3系列产品 Stage 设计规则

仅当 `target_architecture=atlas_a2_a3` 时读取本文件。本文件完整定义 Atlas A2系列产品和
Atlas A3系列产品的独立规则集，不从其它芯片文件继承或补齐规则。设计所需硬件能力与资源上限以目标产品和版本的依据为准；具体语言接口在开发阶段核对。
模型 case 不能代替完整支持域，参考容量和候选方案不能代替目标 SoC 的能力与实测证据。
规则基线与架构能力来源见脚注。[^pr1069-stage-design-rules][^catlass-arch-separation]

## 完整规则

### R01 Stage 计算类型

每个 Stage 只包含 Cube 或 Vector 一类操作，可以包含多个同类型操作。

### R02 Stage 划分

连续同类操作默认合并。存在数据依赖时，必须保证消费所需的数据就绪，但不因此强制拆分 Stage。
拆分时，说明它能让哪个任务或执行单元提前推进，或解决什么存储容量限制；比较合并与拆分的搬运、同步、缓冲占用及完整调用预计耗时，确定划分。

### R03 多任务 Stage 推进

分别确定每批包含多少个任务，以及同一时刻有多少批任务在流水中推进。在满足数据依赖和存储容量约束的前提下，比较任务内 Stage 重叠、任务间重叠及二者结合的方案，综合执行单元空闲、重复搬运和同步开销，以完整调用耗时选择方案。

### R04 Cube/Vector Stage 间数据通路

A2/A3 的 Cube 与 Vector 中间结果通过 GM（用户 workspace）交接。
按生产消费生命周期确定中转空间；同时存活的结果地址不得重叠。

### R05 同执行单元中间结果复用

后续仍由同一 AIV 使用的 Vector 结果优先保留在 UB，
后续仍由 AIC 使用的 Cube 结果优先保留在 L1。

是否继续保留，结合复用间隔、数据大小、片上空间占用，
以及重新搬运或重新计算的成本确定。

### R06 缓冲空间份数

下一份同类数据可与当前数据的消费并行时，为同时处理的数据分配不同缓冲空间；
缓冲份数由生产消费速度、并行任务数、单份数据大小和可用空间决定。
若仅因同步位置阻断并行，先调整同步。

### R07 片上存储容量

按数据生命周期分配并复用片上地址。
分别计算每个 AIV 的 UB，以及每个 AIC 的 L1、L0A、L0B、L0C 使用峰值；
各峰值不得超过对应的可用容量。

没有依赖关系的 Cube Stage 和 Vector Stage 可能并行执行，
其同时存活的数据必须一起计入峰值，地址不得重叠。

### R08 GM 搬运的 L2 Cache

每次 GM 搬运独立决定是否使能 L2 Cache。当前 kernel 内只访问一次且没有复用的数据可以不使能；
会被重复访问、跨 Stage 交接或被多个执行单元消费的数据应使能。

### R09 数值稳定性检查

逐项分析高风险运算的计算 dtype、输入和中间值范围、溢出/下溢、`NaN/Inf`、cast 与 mask 时机。
代数变换必须证明值域、误差和溢出风险保持或改善；无效位置在高风险运算前排除或替换为安全值。

### R10 任务切分与分核

任务切分应匹配当前 case 和可用核数；并行度不足时，必须评估其他合法维度及组合切分（矩阵计算包括 M/N/K）。
逐方案列出任务数、参与核数、每核计算量与搬运量，并计入归约和同步耗时，选择预计完成时间最短的方案。
轮数确定后，参与核数取保持该轮数所需的最小值 `ceil(任务数 / 轮数)`，不因有空闲核就全部启动。

[^pr1069-stage-design-rules]: git:cann/cannbot-skills@4950cbd7c45e0d44cb8ec52598edf53cdc7f16ca:ops/catlass-linear-attention-workflow/references/stage_design_rules.md

[^catlass-arch-separation]: https://gitcode.com/cann/catlass/blob/0d78a73c192fc04741a4fd57c94080209424775c/include/catlass/gemm/tile/copy_l0c_to_gm.hpp
