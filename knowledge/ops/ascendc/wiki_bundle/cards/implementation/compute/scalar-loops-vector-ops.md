---
title: 逐元素标量循环改向量指令：Adds/Muls 链与整数域判定，小 workload 留标量
summary: kernel 里逐元素标量算术或 GetValue/SetValue 循环拖慢向量算子时，改用 Adds/Muls/Subs 标量-向量指令链；条件写入在整数域压成 0/1 指示量再 Cast、乘常量。极小 workload 与短 tile 上向量固定开销反超标量，按阈值分流保留标量路径。
use_when:
  - 内层循环逐元素读 UB 指针做四则运算再写回，profile 里 aiv_scalar_ratio 超过 0.6
  - int32 索引先 Cast 到 float 再比较阈值，边界元素出现 0.01% 量级的 mismatch，像精度噪声
  - 同一 shape 只差一个可选开关（is_causal 这类），打开开关后反而慢了约 2.9 倍
  - 代码注释写着当年为绕过 mask 位序问题临时改成的标量循环
platforms: [a2, 950]
exec_model: [simd]
scope: [kernel]
tags: [domain/compute-vector, symptom/perf-regression, mechanism/scalar-bound, technique/vectorize-scalar, technique/guard-check, api/Adds, api/Muls, api/Subs, api/Maxs, api/Mins, api/Duplicate, api/PipeBarrier]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p95_scalar_elementwise_to_vector.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/fa_950/scalar_elementwise_to_integer_domain_vectorization.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/p_p97_mask_free_additive_piecewise_decomposition_repla.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p97_zero_copy_subtensor.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/scalar_emission_loop_duplicate_batched_cast.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p98_hybrid_scalar_vector_dispatch.md
---

# 逐元素标量循环改向量指令：Adds/Muls 链与整数域判定，小 workload 留标量

## 适用条件

- 用 SIMD 基础 API 写的向量 kernel，标量循环在 UB 内逐元素执行且元素间无数据依赖。
- 三类改写都有上板实测：标量-向量指令链与混合调度阈值来自 910B（a2）；整数域指示量构造（Ascend950DT）、Maxs/Mins 加法分解（950PR，CANN 9.0.0）、VF 外围发射循环消除（950）来自 950 平台。其他平台按机制迁移前先小规模实测。
- 不覆盖归约与排序选 k（见来源与关联的卡片）；行间有数据依赖、含查表或状态机的条件逻辑也不在范围内。

## 要点

**先分清是哪一类标量循环，改法不同。**

| 循环特征 | 改法 |
| --- | --- |
| 逐元素四则运算（裸指针或 GetValue/SetValue） | `Adds`/`Muls`/`Subs` 指令链 |
| 标量比较条件写入（构造掩码、惩罚向量） | 整数域 0/1 指示量，再 Cast 乘常量 |
| 分段激活函数的两分支 Select | `Maxs`/`Mins` 加法分解 |
| 每 chunk 哨兵 `SetValue` 复位、每 tile 逐行 `Cast` 加宽 | `Duplicate` 广播与守卫式批量 Cast |

**纯算术链。** `Adds`、`Muls`、`Subs` 直接接收标量参数，对整段元素同时执行 `y = x OP scalar`，不需要 `Duplicate` 广播再加向量加/乘两步。910B Vector 单元 256-bit 宽度下单条指令处理 8 个 fp32 或 16 个 fp16，标量循环每轮只处理 1 个元素。标量循环算的是 `y[i] = f_n(...f_1(x[i]))` 且中间结果无他用时，整条链映射为等长的向量指令链，中间结果留在 UB 直通消费，省掉每个中间量的 GM 往返。scalar 参数类型须与 tensor 元素类型一致（fp32 tensor 配 float 标量）。链中每个中间 tensor 占 `count × sizeof(T)` 字节，接双缓冲后队列占用翻倍，tileSize 要重新核算。连续向量写同一 buffer 后接 MTE3 搬运前加 `PipeBarrier<PIPE_V>()`。

**条件写入改整数域判定。** 判定必须在整数域完成：先 Cast 到浮点再比较时，`Cast(int32→float32)` 的舍入随 RoundMode 变化，实测用 `CAST_NONE` 时边界列判定翻转，5 个用例出现 0.01% 到 0.23% 的 mismatch，看起来像精度噪声。压成 0/1 之后再 Cast，输入只有 0 和 1，任何舍入模式都精确。

| 判定 | 整数域构造 |
| --- | --- |
| `x > thr` | `min(max(x - thr, 0), 1)` |
| `x >= thr` | `min(max(x - thr + 1, 0), 1)` |
| `x < thr` | `min(max(thr - x, 0), 1)` |
| `x == thr` | `1 - min(abs(x - thr), 1)` |

指示量乘目标常量前必须先压成 0/1：`idx - thr` 可达序列长度量级（如 8192），直接乘 -1e38 量级的惩罚常量会溢出成 -inf，下游 softmax 若依赖有限 mask 值防 NaN，全 mask 行会算出 `(-inf) - (-inf) = NaN`。整条链只用 `Adds`/`Maxs`/`Mins`/`Cast`/`Muls`，不出现 `Compare`/`Select`，从根上绕开 mask 位序坑。改写后的结果应与原标量实现逐位等价，任何偏差都说明构造式错了。

**分段激活函数改 Maxs/Mins 加法分解。** 两个分支在阈值处都归 0 时，`out = mask ? f_pos(x) : f_neg(x)` 可写成 `f_pos(Maxs(x, c)) + f_neg(Mins(x, c))`，位级等价（`Add(x, 0) = x` 在 fp32 下精确）。分支在阈值处非 0（例如两支都带偏置）会双计偏移，先预减偏移或保留 Select 写法。三分支函数优先考虑 `Maxs(Mins(x, hi), lo)` 钳制加单分支，递归展开会让钳制链越叠越长；一支在阈值处发散（如 `1/x`）时钳制只把发散点移位，接缝附近的精度要单独验证。

**VF 外围的标量发射循环。** 标量管按元素串行发射的常量复位循环改两条 `Duplicate`（值哨兵 + 索引零值），逐行 dtype 加宽 `Cast` 改成行距相等守卫下的整 tile 批量 Cast，行距不等（按字节与按元素混算会错位）时回退逐行循环。全部屏障原位保留，`Duplicate` 与后续 VF 读之间的次序仍由原 `PipeBarrier` 保护。收益有两层：发射槽按元素数线性减少只是一层，删掉串行标量相位后向量相位与 MTE 相位恢复重叠是主要的一层，实测收益可远超发射槽模型（一次 cummin 改造实测省 10461.8us，发射槽模型预测约 697us）。

**小 workload 会反向退化。** 极小 count（910B 上 128 以下）时向量化的固定开销可能超过标量；批量 Cast 与屏障的固定开销在短 tile 上摊不掉；取元素批量小于 4 的零拷贝切片也没有收益。已验证的出路是按 workload 分流：大 workload 走 EnQue/DeQue 加向量 API，小 workload 走 AllocTensor、DataCopyPad、裸指针标量处理、FreeTensor，不经队列同步。初始阈值 128 元素（910B 实测），按 profiling 以 16 为步长调；阈值按 `per_tile_elements * sizeof(T)` 取；不同架构阈值不同，950 上的阈值尚属推断。

## 验证与边界

- 实测：910B 上 GroupNorm 用 Adds/Muls 链替代标量归一化循环，bf16 geomean 4.31x；NMS 用 15 条向量指令链替代逐候选框标量 IoU 计算，geomean 11.25x。950DT 上 SparseFlashAttention 的 causal mask penalty 构造改整数域向量化后，s256 1358.1→478.6us（2.84x）、s1024 约 2.67x，精度 37/37 逐位等价；仅开启该开关的用例受益、关闭的用例纹丝不动，可作归因对照。950 上 cummin 发射循环消除的聚合加速 2.0429x。
- 判别线索比 profiling 更早：找一对只差一个开关的用例，本该减少计算的开关反而让耗时大涨，退化代码就在该开关的路径上。整数域改写后若出现精度随机漂移（失败集合每次都变、误差量级跳变），是指示量 buffer 与并发阶段共用或索引缓冲只改了一处使用点；公式错则稳定失败在固定用例。
- 按对齐长度整段计算会在 `[actualCols, alignCols)` 带入未初始化脏数据，下游有兜底也建议显式清零。
- 混合调度的两条路径要核对舍入与类型转换口径一致；分支超过 3 级且收益不明确时保持现状。128 这个初始阈值来自 910B 实测，950 上的对应阈值未实测，先小规模验证再铺开。

## 来源与关联

- 来源：p95_scalar_elementwise_to_vector.md（`contrib/ascendc/optimizations/evolution_strategies/cards/`），支持 Adds/Muls 指令链、类型一致与 UB 容量约束；scalar_elementwise_to_integer_domain_vectorization.md（`ops/ascendc/optimizations/ascendc_performance_strategy/fa_950/`），支持整数域判定、溢出反例与漂移判别签名；p_p97_mask_free_additive_piecewise_decomposition_repla.md（`ops/ascendc/optimizations/`），支持 Maxs/Mins 加法分解及其反例；scalar_emission_loop_duplicate_batched_cast.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持发射循环消除与两层收益；p97_zero_copy_subtensor.md、p98_hybrid_scalar_vector_dispatch.md（`contrib/ascendc/runbooks/performance/`），支持零拷贝切片边界与混合调度阈值。
- 归约链的同类改写见[标量归约链改成折叠树加硬件归约](scalar-reduction-vector-tree.md)；每次调用的 repeat 与尾块组织见[Counter 模式一次调用替代手算 repeat 与尾块](vector-counter-mask-free.md)；指令本身的快慢分级见[向量指令吞吐相差约 16 倍](../../optimization/compute-efficiency/vec-instruction-throughput-tiers.md)；标量广播的 Brcb 写法见[标量广播改 Brcb 与批量向量调用](brcb-scalar-batched-vector.md)。
