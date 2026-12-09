---
type: Optimization
title: "小矩阵免 Host 零填充，改走精确向量路径"
description: "对照真实形状向量乘与原填充 Cube 路径，只有满足数值合同且端到端更快时路由。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.vector, topic.precision, topic.memory]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/host_padding_elision_vector_small_matmul/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：小矩阵免 Host 零填充，改走精确向量路径

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/host_padding_elision_vector_small_matmul.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

小矩阵乘在 Host 侧常把 M/N/K 零填充到 Cube 的对齐粒度（例如 16），再交给 Cube 路径。零填充本身会发射独立的 pad kernel（常见为两个：输入与权重各一个），这些 kernel 的时间被计入算子总时长；同时 Cube 还要计算填充出来的零块。

改造是对足够小的形状绕过「填充 + Cube」：让向量路径直接处理真实 M/N/K，不产生 pad kernel，也不计算零块。向量路径的每元素成本高于 Cube，但小形状下总工作量和固定成本都由「精确尺寸」决定，省掉的两个 pad kernel 与零块计算通常更划算。

反事实：保留 Host 填充时，端到端包含 pad kernel + 填充后的 Cube 计算；精确向量路径没有 pad kernel，计算量按真实尺寸计。

边界：这是按形状路由的策略，不是普遍替代。形状增大后 Cube 的每元素效率优势会超过 pad 成本，此时应回到填充 + Cube 或免填充的 Cube 尾块处理。路由阈值必须由目标设备实测重标定，不能照搬源案例的尺寸。

## 2. 性能问题模式

- 小矩阵算子的时间线上有两个很短的 pad kernel，且总时长被它们显著拉高。
- Cube 计算的有效工作占比低，大量时间花在填充出来的零块上。
- Host 侧每次调用都执行 `constant_pad_nd` 或等价填充，产生额外内存写。
- 形状扫描显示小尺寸区间的耗时与「对齐后尺寸」相关，而不是与真实尺寸相关。

反向判据：形状已对齐、pad kernel 不存在，或形状增大到 Cube 效率占优，则本条不适用。

## 3. 正确性红线

- 向量精确路径必须处理真实 M/N/K，包括非对齐内轴、尾块和零维；允许实现所需合法片上填充，外部读取、有效形状和原零填充语义必须保持。
- 检查输入转换、累加精度与顺序、输出转换和特殊值；按算子合同验证，逐位合同场景不能用容差代替。K=0 保留空归约及 Bias/后处理语义。
- 路由判据只依赖可冻结的形状/ dtype/布局信息，不能依赖运行时数据值。
- 填充路径保留为回退；路由阈值变化时两条路径都要覆盖。
- 若算子语义要求输出形状就是填充后的形状，不能改变对外 shape。

## 4. 泛化条件

适用：

- 微小 M/N/K，Host 填充产生独立 pad kernel，且零块计算占比高。
- 向量路径支持目标 dtype/布局，且每元素成本可接受。
- 形状集合可枚举，路由阈值可实测标定。

不适用 / 需退回：

- 形状已对齐，pad kernel 不存在。
- 形状较大，Cube 效率优势明显。
- 向量路径不支持目标 dtype/布局，或精度契约要求 Cube 的累加顺序。
- 输出必须保持填充后的物理形状。

与 [unaligned_inner_axis_pad_for_cube_efficiency（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/unaligned_inner_axis_pad_for_cube_efficiency/strategy.md) 的分流：后者在 Cube 路径内补零换取效率档位；本条在小形状下完全绕开填充与 Cube。与 [tiling_clamp_to_true_extent](tiling_clamp_to_true_extent.md) 的分流：后者让 tiling 按真实 M/N 截断、减少 padding tile 空转；本条改计算单元路由。与 [degenerate_matmul_vector_route（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/degenerate_matmul_vector_route/strategy.md) 的分流：后者处理退化形态（如 M=1）的向量等价；本条按「小尺寸 + pad kernel 成本」路由。

## 5. 实施步骤

1. 在时间线上确认目标实现实际存在的 pad kernel 数量与耗时，以及零块计算占比。
2. 枚举小形状集合，测量「填充 + Cube」与「精确向量」两条路径的端到端。
3. 标定路由阈值，写入 host tiling/路由分支；保留两条路径。
4. 对齐 dtype/精度/舍入契约，逐形状比较输出。
5. 覆盖非对齐、尾块、零维和边界形状。
6. 形状增大后回归 Cube 路径，核对多维准入边界两侧。精度失败、不支持或端到端无稳定净收益时走原路径。

## 6. LLM 前置问题

pad kernel 是否真实存在、耗时多少？零块计算占比多少？向量路径是否支持目标 dtype/布局？路由阈值由哪组实测标定？两条路径的输出精度是否一致？

## 7. 验收标准

小形状端到端改善，pad kernel 消失或不再计入关键路径；Cube 路径在大形状不退化；两条路径输出按精度合同一致；路由阈值两侧、非对齐和尾块全部覆盖。若向量路径精度或性能不达标，保留填充路径并重新标定阈值。

## 检索卡（短卡）

动作：只在通过数值和性能准入的小形状，改派发到直接处理真实 M/N/K 的向量实现。
适用：原 Cube 路径的 pad launch 或空算量位于关键路径。
限制：输入转换、累加/输出精度、非对齐尾部和 K=0 语义须满足合同。
范围：小矩阵乘的 Host 路由。
检索词：host_padding_elision_vector_small_matmul、padding、微小形状、向量 Matmul。
机会：省去可测的 pad launch 和无效计算。
代价：向量乘吞吐可能低，且需双路径精度和形状边界维护。
