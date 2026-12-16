---
type: Optimization
title: 小批量 decode 的 Cube+Vector 混合 kernel：固定开销主导时缩减 launch 规模、每核单轮 K 驻留 L1（mhc_pre_sinkhorn
  两个 decode 样例实测时延 -33.5%、-36.6%）
description: Ascend 910B3 上 mhc_pre_sinkhorn 的 decode 形态（无梯度、bs≤32）有效矩阵乘只有约 1.4µs，耗时由
  AIC/AIV 标量指令和核间同步等固定开销决定。新增 tilingKey=3 的精简路径：launch 从 20 AIC+40 AIV 缩到 8 AIC+16
  AIV，每核只处理一轮 K 并让 A/B 各自的切片整段驻留单个 L1 槽位，Cube 内层 K 块从 32 加大到 256。两个 decode 样例
  经组合优化后，kernel 时延从 31.10µs 降到 20.69µs（-33.5%）、从 30.04µs 降到 19.04µs（-36.6%）；所测 prefill
  对照仍走 tilingKey=0，变化在噪声内。
tags:
- task.optimization
- topic.implementation.kernel_launch
- topic.tiling
- topic.programming_model.execution_unit.cube
status: stable
sources:
- resource: https://gitcode.com/cann/ops-transformer/blob/f3e070d052376ab2c438f4beb933a1930302c1bf/mhc/mhc_pre_sinkhorn/op_kernel/mhc_pre_sinkhorn_tiny_core.h
  role: implementation
- resource: https://gitcode.com/cann/ops-transformer/blob/f3e070d052376ab2c438f4beb933a1930302c1bf/mhc/mhc_pre_sinkhorn/op_host/op_tiling/mhc_pre_sinkhorn_tiling.cpp
  role: implementation
- resource: https://gitcode.com/cann/ops-transformer/blob/f3e070d052376ab2c438f4beb933a1930302c1bf/mhc/mhc_pre_sinkhorn/op_kernel/mhc_pre_sinkhorn_tiling_key.h
  role: supporting
- resource: https://gitcode.com/cann/ops-transformer/merge_requests/16117
  role: evidence
- resource: https://gitcode.com/cann/ops-transformer/merge_requests/16267
  role: evidence
- resource: https://gitcode.com/cann/ops-transformer/blob/0ee4495bc70a1a5d4f0a5b71028676dfea21e574/mhc/mhc_pre_sinkhorn/op_kernel/mhc_pre_sinkhorn_tiny_core.h
  role: implementation
created_at: '2026-12-14T08:33:21Z'
updated_at: '2026-12-15T02:24:36Z'
platforms:
- a2
---

# 小批量 decode 的 Cube+Vector 混合 kernel：缩减 launch 规模并让每核单轮 K 驻留 L1

## 结论

本卡讲的是 `mhc_pre_sinkhorn` 在 Ascend 910B3 上的做法。这个算子只处理极小批量（decode，一到几十个 token）时，按 kernel 本体的耗时归因，有效矩阵乘只占很小一部分，其余时间花在与数据量无关的固定开销上：AIC 的标量指令、AIV 的标量指令和核间同步。在这种形态下继续优化计算几乎没有空间，所以改为精简执行结构。做法有四点：

1. **launch 规模与数据量对齐**：原路径固定启动 20 个 AIC 和 40 个 AIV，精简路径改为 8 个 AIC 和 16 个 AIV。
2. **每核只处理一轮 K，A、B 各自的切片整段放进 L1 的一个槽位**：原路径（tilingKey=1）支持多轮 K 搬运和 L1 双缓冲预取。AIC 减到 8 个后，每核的 K 切片增大，实测的两个样例分别为 2560 和 1792，仍然一次放进单个 L1 槽位，不需要多轮搬运。
3. **加大 Cube 内层的 K 块**：内层 MMAD 的 K 块从 32 加大到 256，减少每核的标量和指令发射循环。
4. **在同一个接口内用新的 tilingKey 分流**：Host 侧按形状和平台资源决定是否进入精简路径，条件不满足时回到原路径，接口和调用方不变。

该算子在 910B3 上测得的两个 decode 样例，经上述组合优化后 kernel 时延分别降低 33.5% 和 36.6%。所测的 prefill 对照在改动前后都走 tilingKey=0，变化在噪声内。实测的两个样例在原路径上也只跑一轮 K，所以收益不来自 K 搬运轮数的减少。其他小批量算子应先用 profiling 确认瓶颈是否同样在固定开销上。

## 判断依据：先确认时间花在哪里

优化前先用 kernel 本体的耗时（msprof 的 Task Duration）做归因。Ascend 910B3 上 decode 形态的原路径测得：

| 项目 | 耗时 |
|---|---|
| AIC 标量段 | 11.9 µs |
| AIV 标量段 | 7.3 µs |
| 核间同步握手 | PR 未给出单独数值，与前两项共同构成主要耗时 |
| 有效矩阵乘（MAC） | 约 1.4 µs |

有效计算只有一微秒多，说明瓶颈不在计算，继续压缩矩阵乘的收益很小。优化对象应当是随 launch 规模变化的标量和同步开销。

## 做法与保持不变的部分

| 项目 | 原路径（tilingKey=1） | 精简路径（tilingKey=3） |
|---|---|---|
| launch 规模 | 20 个 AIC + 40 个 AIV | 8 个 AIC + 16 个 AIV（`cubeCoreNum` 置 8 后由 `SetBlockDim` 下发），kernel 类型仍为 `KERNEL_TYPE_MIX_AIC_1_2` |
| K 维切分 | 支持多轮 K 搬运和 L1 双缓冲预取。实测的两个样例每核 K 切片不超过 1024，只跑一轮 | 每核一轮 K（`cvLoopKSize` 与 `multCoreSplitKSize` 相等）。实测的两个样例每核 K 切片分别为 2560 和 1792，A、B 各自的切片整段放进单个 L1 槽位 |
| Cube 内层 MMAD 的 K 块 | 32 | 256（`TINY_K_L0_SIZE`） |
| Part2（Vector 段） | 完整流程，含只在需要梯度时执行的分支 | 原流程去掉这些分支 |

原路径上，实测的两个样例 `cvLoopKSize` 都是 1024。`d=5120` 时每核 K 切片是 1024，`d=3584` 时每核最多 768（最后一块 512），所以每核也只跑一轮。

精简路径原样复用了原路径 Part1 和 Part2 的同步与数值协议。两条路径沿用相同的 workspace 布局规则、归约算法和尾处理公式。实际切换路径时，K 切分和部分和的分组会改变，例如 `d=5120` 时 K 从 20 份 × 1024 变为 8 份 × 2560，FP32 求和顺序可能不同，精度以“正确性边界”一节所列样例的实测结果为准。改动集中在 launch 规模、Cube 内部分块和 Part2 的分支删减。

## 进入条件与回退

Host 侧 tiling 按下面的条件决定是否选择精简路径。条件都满足时，精简路径优先于 tilingKey=1；前面的条件不满足或资源检查未通过，就沿用原有路由（tilingKey 0、1、2）。

| 条件 | 取值 |
|---|---|
| 环境变量 `MHC_PRE_TINYBS` | `auto`（默认）、`on` 或 `off`；`off` 时不进入精简路径 |
| 是否需要梯度 | `needGrad` 为假。反向所需的输出依赖原路径的中间量 |
| K 的长度 | `hcMult × d` 不超过 65535。超过时 B 矩阵的 ND→NZ 搬运行距会超出 `Nd2NzParams.srcDValue` 的 uint16 范围，改走 m-split 路径 |
| token 行数 `bs`（接口的 `bs × seq_len` 展平后的行数） | `auto` 模式下不超过 32。`on` 模式只跳过这一条判断，仍要通过资源检查 |
| 平台核数 | AIC 不少于 8 个，AIV 不少于 16 个 |
| 平台存储容量 | 通过资源检查。L1 要放得下 A、B 各自的切片，L0A、L0B 按双缓冲计算，L0C 至少 64 KiB；查不到平台内存容量时视为不通过 |

每核的 K 切分长度 `splitK` 取 `RoundUp(CeilDiv(hcMult × d, 8), 256)`。

资源检查按下面的需求逐项比较。令 A、B 分别为 `mL1Size`、`hcMix` 向上对齐到 16 后的行数：

- L1 需求：(A + B) × splitK × 4 B
- L0A 需求：2 × A × 256 × 4 B
- L0B 需求：2 × B × 256 × 4 B
- L0C：至少 64 KiB

`on` 模式也不能绕过资源检查。例如在 910B3 上取 `MHC_PRE_TINYBS=on`、无梯度、`x=(1, 33, 4, 2048)`：splitK 为 1024，A、B 分别为 48 行和 32 行。L1 需求是 327680 B，放得下；但 L0A 需求是 2 × 48 × 256 × 4 = 98304 B，超过 910B3 的 65536 B，这个 shape 仍走原有路由。

## 实测收益

数据来自 PR !16117：msprof 的 Task Duration 中位数，Ascend 910B3（PR 记为“每 shape 2×6 timed”）。

| shape（`needGrad=false`） | 原路径（tilingKey=1） | 精简路径（tilingKey=3） | 变化 |
|---|---|---|---|
| `(1, 6, 4, 5120)` decode | 31.10 µs | 20.69 µs | -33.5%（稳态 -35.3%） |
| `(1, 3, 4, 3584)` decode | 30.04 µs | 19.04 µs | -36.6%（稳态 -37.2%） |
| `(1, 2049, 4, 3584)` prefill（对照，走 tilingKey=0） | 171.83 µs | 172.29 µs | 噪声范围内 |

微指标上，AIC 标量段从 11.9 µs 降到 6.6 µs，AIV 总时间从 21.9 µs 降到 17.7 µs（PR 记为 T=6），与固定开销减少的预期一致。

## 正确性边界

- **与原路径的差异在 ULP 级**：在同一个安装包内用 `MHC_PRE_TINYBS=off` 强制走原路径做对比，`hIn`、`hPost`、`hRes` 的差异不超过 1 个 BF16 ULP，最大相对误差小于 7e-5。差异来自 K 切分长度的变化，例如 `d=5120` 时从 20 份 × 1024 变为 8 份 × 2560，它改变了 FP32 部分和的结合顺序。两个 decode shape 都通过了 CPU FP64 参考实现的校准。
- **premix（V2 接口）路径**：PR 中的 premix 例程（bs=6、d=4096、`need_backward=false`）上，精简路径与原路径的输出逐行一致。
- **跨轮复用的 UB 缓冲要先同步再覆写**：精简路径合入后，PR !16267 补上了 `premixLocal` 搬运前的 V→MTE2 同步。这个缓冲在 rowLoop 的多轮之间复用，上一轮的 Vector 计算可能还在读取，下一轮的 MTE2 搬运就开始覆写，存在数据竞争。
- **这次修复的验证分两组对照**：第一组是 premix 加精简路径对照原路径（tilingKey=1），各 shape 连续运行 200 次，200 次全部逐位一致；补上同步后，这个组合的时延平均增加 0.27 µs（0.90%，最大 1.64%）。第二组是非 premix、m-split、prefill 三种形态对照修复前的输出，32 份 dump 文件全部逐字节一致；其中非 premix 加精简路径的时延变化在 ±0.25% 以内，prefill 为 +0.47%，都在噪声内。

## 不适用的情况

- 需要梯度（`needGrad` 为真）时不进入精简路径。
- 大批量下没有收益证据。token 行数超过 32 时，`auto` 模式不会选择精简路径。本卡的收益数据只覆盖上表中的两个 decode 样例。
- `hcMult × d` 超过 65535 时不进入精简路径。
- 资源检查未通过时不进入精简路径，回到原有路由。查不到平台存储容量和容量不足都属于这种情况，设置 `on` 也一样。
- 资源检查通过之后，如果 UB 放不下第一阶段的缓冲或最小的 d 分块，tiling 会直接返回失败（`GRAPH_FAILED`），不再回退到原路径。
- 收益数据只在 Ascend 910B3 上采集，PR 没有注明 CANN 版本。其他平台没有验证数据；dtype 方面只有 PR !16267 的正确性验证覆盖了 bf16 和 fp16。

## 验证方法

PR 用了下面几种验证方式，迁移到其他算子时可以照做：

1. **同包开关对照**：用环境变量在同一个安装包内切换精简路径和原路径，直接比较两者的时延和输出。
2. **独立参考实现**：与 CPU 的 FP64 参考实现对比，确认两条路径都通过精度校准。
3. **不进入新路径的形态作对照**：同时测量 prefill 等不进入精简路径的 shape，确认它们没有变化。
4. **按微指标核对归因**：记录优化前后的 AIC 标量段耗时和 AIV 总时间，与固定开销减少的预期对照。

## 相关知识

- [MhcPreSinkhorn A2/A3 ACLNN 算子知识](../../../../ops/ascendc/operators/aclnn/transformer/mhc/mhc_pre_sinkhorn.md)：该算子的接口语义、既有路由和 kernel 实现总览，基于较早版本（提交 `be33d95b`）的源码。
- [L2 核间层瓶颈判定规则语义（长尾/离散度/切核不足/头开销/host 下发）](../../../../ops/ascendc/optimizations/opstune/rules/l2_inter_core_bound_rules.md)：一般规则。头开销占比高时先减核，本卡是一个在 decode 形态上实测生效的减核案例。
- [F26：用 `MIX_AIC_1_2` 把两段独立阶段合成一次 launch，比两个单引擎 launch 更贵](../evolution_strategies/discovered/f26_mix_aic_1_2_costs_more_than_two_single_engine_launches_910b2c.md)：适用边界不同。F26 讨论的是把两个原本独立的单引擎 launch 合并成一次 MIX launch；本卡的基线本来就是一次 MIX launch，改动只是缩小这次 launch 的核数规模，两者不冲突。
- [X191：launch 数作为显式成本维 + 按规模门控的双路径](../evolution_strategies/discovered/disc_x191.md)：同样把 launch 开销当作显式成本，并按规模门控选择路径。X191 针对纯 AIV 流水的 launch 次数，本卡针对单次 MIX launch 的核数规模。
