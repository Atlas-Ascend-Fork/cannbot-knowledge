---
type: Guide
title: 比较 shape 分块的全路径代价与计时范围
description: 将启动、重读、工作区、同步和 host 准备与具体 shape 配对，区分冷启动、eager 和图重放。
tags:
- task.implementation
- topic.implementation.tiling
status: draft
sources:
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/a7893e5a0bc2712c0f60c5242ecc0e9480347bfc/skills/ascend-op-workflow/references/tiling/runtime-cost.md
  role: primary
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/e5e95d15403190acff21cd092e65c2b0f75f661f/skills/ascend-op-workflow/references/tiling-knowledge/common/runtime-cost.md
created_at: '2026-11-27T01:50:13Z'
updated_at: '2026-11-28T01:13:56Z'
platforms: []
---

# 比较 shape 分块的全路径代价与计时范围

对每组相关 shape，先核容量、实参范围和精度，再比较可行的核间分发和核内流水。只展开方案之间确实不同的代价，标出实测、静态计数和未知项。

| 代价 | 计算和核对方式 |
| --- | --- |
| Host 准备 | 明确哪些调用会发生平台查询、tiling 求解、参数发布、H2D、workspace 分配与清零。无法证实复用时将其列为未证实。 |
| GM 和工作区 | 分阶段计实际要读写的逻辑字节，含重读、partial 与合并，不把这份账本当成实测 HBM 流量。对照 [AddRmsNorm 两遍](add_rmsnorm_resident_recompute_traffic.md)。 |
| 计算与流水 | 看有效任务、尾波、实际 DMA/向量操作粒度、临时转换、循环和事件等待。小 Gather 或标量往返在 UB 内也有开销。源码调用数无法直接给出指令数或周期。 |
| 依赖与启动 | 分阶段实现要计额外启动、跨核或跨阶段同步和额外清理。核间拆分可能提高可用并行度，同时也增加这些代价。 |

例，假设某行统计新增独立合并 kernel，`S=8` 个分区各写出一份 16 B partial，合并阶段每份读一次。每行新增逻辑读写至少 `8·16·2=256 B`，另有合并算术、发起和等待。这个例子用来比候选；实际 workspace 受槽对齐、分区和平台影响。固定同一 shape 再比较，而不是把不同路线的核时和整体调用时间混在一起。

## 温态与缓存边界

- 冷启动可以包括首次模块加载、平台查询、编译或加载、初始分配。
- eager 稳态按真实重复调用口径核对参数发布、launch、同步与执行。与预热轮分开报告。
- 图模式分开核捕获与重放；捕获时初始化或分配一次的开销不能写成每次重放的 kernel 耗时。跨方案用相同阶段和计时边界，保持输入、构建方式、对比协议一致。

若设计缓存，核 device、影响数据流的 shape/attr/dtype/layout、宿主／流上下文、完成前资源寿命和失败处理。输入值会改变路由或参数时相应部分需要失效。[既有缓存漏 scalar 反例](../../runbooks/compilation/aclnn_l2_cache_key_missing_scalar_partial_mismatch.md)说明只比张量元数据不一定足够；并发情况下还须有安全首次构建、发布与回收机制。一次命中或单 stream 时间不能证明并发安全。

精度、分支覆盖、资源合法、绝对耗时、配对收益分别记录。原协议下有同口径基线时才报告相对收益；采用阶段和指标的解释见[性能指南](../performance/index.md)。
