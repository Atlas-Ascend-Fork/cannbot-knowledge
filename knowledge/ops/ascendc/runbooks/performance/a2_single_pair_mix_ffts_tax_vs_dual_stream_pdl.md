---
type: "Runbook"
title: "A2 单对 Vector-Cube 跨核重叠：MIX_AIC_1_2 的 FFTS+ 启动税反超核内交接收益与双流零 Epoch PDL 边界"
description: "Atlas A2（910B4，CANN 9.2.1）上单对 Vector→Cube 算子（RMSNorm+Linear、SwiGLU+DownProj）采用 MIX_AIC_1_2 + 原生 CrossCoreSetFlag<0x2> 虽将核内交接压至 0.28–0.30 µs，但单次启动背负 +4.60–7.53 µs FFTS+ 税，导致端到端 NPUGraph P50 跨双算子 75/75 全败于双流零 Epoch PDL；同时记录双流 GM 同步的两类高发陷阱（20 核紧循环 dcci 致 L2 一致性目录风暴拖慢 AIV ~3×，以及 N < num_aic * tile_n 空闲 AIC 核早退留脏标志致 50× ACLGraph 回放失效）。"
tags:
  - task.optimization
  - task.debugging
  - topic.implementation.synchronization
  - topic.implementation.kernel_launch
  - topic.performance.analysis
status: stable
sources: []
created_at: "2026-12-24T13:10:00Z"
updated_at: "2026-12-25T02:20:00Z"
platforms: ["a2"]
---

# A2 单对 Vector-Cube 跨核重叠：MIX_AIC_1_2 的 FFTS+ 启动税反超核内交接收益与双流零 Epoch PDL 边界

## 现象

在 Atlas A2（Ascend 910B4，20 AIC + 40 AIV，192 MB L2，CANN 9.2.1 / PyTorch 2.9.0 / `torch_npu 2.9.0`）上为大模型 Decode 阶段（`M = 1..128`）实现两类单对 Vector → Cube 算子跨核重叠（`RMSNorm -> Linear` 与 `SwiGLU -> DownProj`）时，出现两类反直觉现象：

1. **核内赢、端到端输（单算子 `MIX_AIC_1_2` 反转）**：即使为 `KERNEL_TYPE_MIX_AIC_1_2` 配齐 100% 硬件原生同步（`SetFlag/WaitFlag<MTE3_S>` → `AscendC::SyncAll<true>()` → `AscendC::CrossCoreSetFlag<0x2, PIPE_MTE3>(6)` / `CrossCoreWaitFlag(6)`），50 MHz `GetSystemCycle()` 核内总耗时确实优于双流版本（如 `RMSNorm+Linear (128,4096)` 核内 `35.26 µs` vs `38.74 µs`），但在 `torch.npu.NPUGraph`（`inner_iters = 100`，P50）端到端墙钟测量中，单算子 `MIX_AIC_1_2` 跨两类算子 **75 / 75 全部慢于双流零 Epoch PDL（`AIV_ONLY || AIC_ONLY`）**。
2. **双流 GM 同步的两类隐蔽退化与失效**：
   - 若 20 个 AIC 核在权重预取后紧循环反复调用 `DataCacheCleanAndInvalid (dcci)` 轮询同步标志、且 AIV core 0 多次 `dcci` 检查其余 39 个 AIV 核，原本单跑约 `8–9 µs` 的 `M=64` `RMSNorm` AIV 核会被拖慢至 **`21.6–24.0 µs`（约 3× 退化）**；
   - 当 `N < num_aic * tile_n`（本例 20 AIC × `tile_n = 16` 即 `N < 320`；若算子采用 `BN = 64` 或 `128`，则对应 `N < 1280` 或 `N < 2560`）存在无计算任务的尾号 AIC 核（`my_n_total == 0`）时，若空闲核在消费/清零同步标志前提前 `return`，单次运行可通过，但在 `NPUGraph` / `ACLGraph` 连续 50 次原地覆写输入回放中会因残留脏标志引发精度错乱或死锁。

## 适用场景

- 工程形态：Ascend C 自定义算子中单对 Vector → Cube 生产者–消费者跨核异步重叠（PDL，例如 `RMSNorm -> Linear`、`SwiGLU -> DownProj`），采用 `NPUGraph` / `ACLGraph` 捕获执行。
- API 路径：`KERNEL_TYPE_AIV_ONLY`、`KERNEL_TYPE_AIC_ONLY`、`KERNEL_TYPE_MIX_AIC_1_2`、`AscendC::SyncAll<true>()`、`AscendC::CrossCoreSetFlag<0x2, PIPE_MTE3>`、`AscendC::CrossCoreWaitFlag`、`DataCacheCleanAndInvalid`、`GetSystemCycle()`。
- 验证过的平台与 CANN 版本：Atlas A2（Ascend 910B4，`dav-c220`），CANN 9.2.1，PyTorch 2.9.0 / `torch_npu 2.9.0`（与 Frontmatter `platforms: ["a2"]` 一致）。
- 适用粒度：`platform_wide`（单对 Producer–Consumer 跨核启动开销对比方法与同步选型边界）。
- 路线优先级：单对算子跨核重叠推荐 `recommended_fastpath`（零 Epoch 双流 PDL）；单次启动内含数十次 AIV↔AIC 交接的多阶段 Persistent Super-Kernel（如 FlashAttention、线性注意力多轮递推、整层 Block 融合）不适用本卡退化结论，应选 `MIX_AIC_1_2` + 原生 `CrossCoreSetFlag<0x2>`。
- 明确不适用 / 未验证场景：Ascend 950（`arch35`）具备 Cube→UB 片上直通（`useDirectFp32Ub` + `CrossCoreSetFlag<0x4, PIPE_V>`），其启动开销与片上交接模型不在本卡测量范围内（未验证）。

## 判别方法

### 1. 异构空核微探针（必须测真实异构双流，勿用同构空核近似）

在 `NPUGraph`（`inner_iters = 100`）下实测最小空核发射与同步底噪（910B4，CANN 9.2.1）：

| 空核 / 启动模式 | P50 (`µs`) | P95 (`µs`) | 判定含义 |
|---|---:|---:|---|
| `empty_aiv(1)` / `empty_aic(20)` / `empty_aiv(40)` | `1.25 / 2.54 / 4.64` | `1.64 / 2.65 / 4.73` | 纯单引擎发射基线（`M=1` 可缩放到 1 个 AIV） |
| `empty_serial(AIV1 -> AIC20)` | `3.08` | `3.22` | `M=1` 单流串行底噪 |
| `empty_dual_stream(AIV1 \|\| AIC20)` | `3.82` | `3.96` | 双流 fork/join 净开销 `+0.74 µs` |
| `empty_serial(AIV40 -> AIC20)` | `6.51` | `6.73` | 满核单流串行底噪 |
| `empty_dual_stream(AIV40 \|\| AIC20)` | `6.75` | `6.82` | 双流 fork/join 净开销 `+0.24 µs` |
| `empty_mix(20)`（`KERNEL_TYPE_MIX_AIC_1_2`） | `9.17` | `9.29` | 仅 FFTS+ 空核启动已高于双流 `+2.42–5.35 µs` |
| `empty_mix(20) + SyncAll<false>()` | `11.69` | `11.82` | 全芯片跨类屏障 `+2.52 µs` |
| `empty_mix(20) + SyncAll<true>() + CCFlag<0x2>` | `11.35` | `11.54` | 比真实异构双流高 `+4.60 µs`（`M>=40`）至 `+7.53 µs`（`M=1`） |

### 2. 50 MHz 核内周期时间线（`GetSystemCycle()` 原始观测）

当核内时间线显示 `MIX` 更快、而 `NPUGraph` P50 反而 `PDL` 更快时，即可确认命中 FFTS+ 启动税主导区间：

```text
[RMSNorm + Linear, Ascend 910B4, 50 MHz GetSystemCycle()]
( 64,4096) PDL_V6: aiv=[ 0.00..13.20] | aic_start= 3.48 pref_iss= 8.46 sync_done=13.44 aic_done=28.60 us (handoff=+0.24 us)
( 64,4096) MIX_V6: aiv=[ 0.00.. 9.34] | aic_start= 1.72 pref_iss= 2.44 sync_done= 9.62 aic_done=27.90 us (handoff=+0.28 us)
(128,4096) PDL_V6: aiv=[ 0.00..18.08] | aic_start= 3.24 pref_iss= 9.28 sync_done=18.70 aic_done=38.74 us (handoff=+0.62 us)
(128,4096) MIX_V6: aiv=[ 0.00..14.62] | aic_start= 5.30 pref_iss= 5.84 sync_done=14.92 aic_done=35.26 us (handoff=+0.30 us)

[SwiGLU + DownProj, Ascend 910B4, 50 MHz GetSystemCycle()]
( 64,4096,8192) PDL: aiv=[ 0.00..16.36] | aic_start= 6.34 pref_iss=10.10 sync_done=16.94 aic_done=54.68 us (handoff=+0.58 us)
( 64,4096,8192) MIX: aiv=[ 0.00..15.04] | aic_start= 3.80 pref_iss=10.78 sync_done=15.32 aic_done=46.00 us (handoff=+0.28 us)
```

### 3. `dcci` 一致性目录风暴与脏标志判定

- **L2 一致性目录风暴探针**：对比同一 `RMSNorm` AIV 核单跑耗时与开启 20 核 AIC 并行轮询时的 `aiv` 周期区间；若 AIV 单阶段耗时从 `~8–9 µs` 骤增至 `21.6–24.0 µs`（约 3×），且 AIC 轮询循环内紧贴调用 `dcci`，即可确认一致性目录竞争。
- **脏标志探针**：在 `NPUGraph` / `ACLGraph` 捕获后，连续执行 **50 次原地覆写输入张量的图回放**并逐轮检查输出误差与 `N < num_aic * tile_n`（本例 20 AIC × `tile_n = 16` 即 `N < 320`）等存在空闲核的边界 shape；若首轮通过、后续轮次报错或挂死，检查是否存在空闲核早退跳过标志清零。

## 根因

1. **单次 FFTS+ 启动税大于单次交接收益**：`MIX_AIC_1_2` 单次启动+收尾自带 `+4.60–7.53 µs` FFTS+ 固定调度税（相对真实异构双流 `AIV || AIC`）；单对 Producer–Consumer 算子只发生 1 次跨核交接，核内节省的 `0.7–3.5 µs` 无法覆盖固定启动税。
2. **20 核紧循环 `dcci` 打爆 L2 一致性目录**：多个 AIC 核在权重预取后紧循环刷 `dcci` 轮询同步标志、叠加 AIV core 0 多次 `dcci` 检查，持续占用片上缓存一致性带宽，连带拖慢正在执行的 AIV 访存。
3. **空闲核早退留下未消费同步标志**：AIV 一次性广播 20 个 64B 对齐的私有标志行后，若满足 `N < num_aic * tile_n`（本例 `20 × 16 = 320`）的尾号 AIC 核因 `my_n_total == 0` 提前 `return` 而未清零自身标志行，下一轮图回放启动时残留值会破坏零 Epoch 同步协议。

## 设计决策

1. **按交接次数决定架构选型**：
   - 单对 Producer–Consumer 算子（1 次 AIV→AIC 交接，如 `RMSNorm+Linear`、`SwiGLU+DownProj`）：选用 **零 Epoch 双流 PDL**（`AIV_ONLY` 与 `AIC_ONLY` 分置独立 `.cpp` 编译单元，经双流并发重叠 AIC 权重预取与 AIV 计算）。
   - 多阶段 Persistent Super-Kernel（单次发射内含数十次 AIV↔AIC 交接）：FFTS+ 固定启动税被多轮交接摊薄，选用 **`MIX_AIC_1_2` + `SetFlag/WaitFlag<MTE3_S>` + `SyncAll<true>()` + `CrossCoreSetFlag<0x2, PIPE_MTE3>`**。
2. **双流零 Epoch 同步防风暴与防脏标志做法**：
   - **AIV 侧全程零 `dcci`（仅限 DMA↔GM 路径）**：AIV core 0 用 1 次 `MTE2 DataCopy` 突发读回 `aiv_done` 标志，汇聚完成后用 1 次 1280B `MTE3 DataCopy` 广播全部 20 个 64B Cacheline 对齐的 `flags[0..19] = 1` 并顺手 1 次 `MTE3` 清零 `aiv_done`；因 DMA（`MTE2`/`MTE3`）↔ GM 通路不经过核内标量 D-Cache，AIV 侧无需调用 `dcci`；
   - **AIC 侧保留单行 `dcci` 保障标量可见性，仅靠退避降低刷写频率（并非取消 AIC `dcci`）**：AIC 侧以标量指针轮询自身 64B 对齐私有标志行 `&flags[bid * 16]`，每轮读前仍须调用单缓存行 `DataCacheCleanAndInvalid<uint8_t, CacheLine::SINGLE_CACHE_LINE, DcciDst::CACHELINE_OUT>` 使本地标量 D-Cache 失效，确保观测到 AIV `MTE3` 写入的 `1`；读到 `1` 标量写回 `0` 后同样补 1 次单行 `dcci` 刷出；关键是在两次轮询之间插入约 64 次 `volatile` 标量空转退避（约 `0.15 µs` 节拍），既防止标量 D-Cache 缓存旧值挂死，又将 20 核一致性目录请求压低至不拖慢并发 AIV 的区间；
   - **空闲核不早退**：即使 `my_n_total == 0`（如 `N < num_aic * tile_n`），全部 20 个 AIC 核仍须完成等待并自清零各自 64B 私有标志行后再返回。

## 预防

- 选型前先跑一组真实异构空核微探针（`empty_dual_stream(AIV || AIC)` vs `empty_mix + SyncAll<true> + CCFlag`），不要仅凭 `GetSystemCycle()` 核内数据直接拍板 `MIX`。
- 禁止在同一 `.cpp` 编译单元混写 `AIV_ONLY`、`AIC_ONLY` 与 `MIX_AIC_1_2`；`AIV_ONLY` 核内禁止调用无参 `AscendC::SyncAll<true>()`（会挂死超时）。
- 凡含 GM 同步标志的自定义核，上线前强制执行 **50 次原地覆写输入 `ACLGraph`/`NPUGraph` 回放**，并按当前算子实际切分显式覆盖 `N < num_aic * tile_n`（例如本例 20 AIC × `tile_n = 16` 即 `N < 320`，若 `BN = 64/128` 则需覆盖 `N < 1280/2560`）存在空闲核的边界 shape。

## 验证信号

- 异构空核探针（`NPUGraph` `inner_iters=100`）：`empty_dual_stream(AIV1||AIC20)` P50 `3.82 µs`、`empty_dual_stream(AIV40||AIC20)` P50 `6.75 µs`，而 `empty_mix(20) + SyncAll<true>() + CrossCoreSetFlag<0x2>` P50 `11.35 µs`，差值 `+4.60–7.53 µs`（来源平台：a2；证据等级：tool_observed）。
- `RMSNorm + Linear`（V6，纯 ND FP16 权重）：39/39 形状（L2-Cold >320 MB 独立权重环 18/18 + L2-Hot 21/21）`PDL_V6` 全部快于原生 `CrossCoreSetFlag<0x2>` 的 `MIX_V6`；且 L2-Cold 18/18 全胜 `aclnnOut`（`+3.7%` 至 `+8.9%`）与 `FRACTAL_NZ aclnnNZ`（`+1.9%` 至 `+8.6%`），纯跨核重叠 `PDL/Serial` 净收益 `+1.7%` 至 `+10.3%`（来源平台：a2；证据等级：tool_observed）。
- `SwiGLU + DownProj`（Gen 2）：36/36 形状（L2-Hot 18 + L2-Cold 18）零 Epoch 双流 PDL 全部快于原生 `MIX`，与 `RMSNorm+Linear` 合计 **75 / 75** 全胜（来源平台：a2；证据等级：tool_observed）。
- 消除 20 核紧循环 `dcci` 改为 AIV 单次 MTE2/MTE3 突发 + AIC 单行 `dcci` 配 64 周期标量退避后，`M=64/128` 场景端到端回落 `6–7 µs`，AIV 不再从 `~8–9 µs` 退化至 `21.6–24.0 µs`（来源平台：a2；证据等级：tool_observed）。
- 空闲核强制自清零 64B 私有标志行后，`RMSNorm+Linear` 与 `SwiGLU+DownProj` 全部形状（含本例 `20 AIC × tile_n=16` 下 `N < 320` 的 `N < num_aic * tile_n` 边界）通过 50 次原地覆写输入 `ACLGraph` 连续回放，零脏标志、零死锁（来源平台：a2；证据等级：tool_observed）。

## 相邻卡分工

- [F26: 用 MIX_AIC_1_2 把两段独立阶段合成一次 launch 比两个单引擎 launch 更贵](../../../../contrib/ascendc/optimizations/evolution_strategies/discovered/f26_mix_aic_1_2_costs_more_than_two_single_engine_launches_910b2c.md)：F26 论证 910B2C 上把两段独立单引擎阶段合并为 `MIX` 比串行两次 launch 更贵；本卡进一步覆盖**跨核并发重叠（双流零 Epoch PDL）**场景，补充真实异构双流空核探针、50 MHz 核内赢但端到端反转的定量分水岭，以及双流 GM 同步的 `dcci` 目录风暴与 50× 图回放脏标志处置闭环。
- [DataCacheCleanAndInvalid 是标量缓存刷写而非 GM 可见性屏障](../runtime/datacachecleanandinvalid_scalar_cache_flush_not_gm_fence.md)：该卡从头文件与指令层面界定 `dcci` 的标量缓存语义（不作为 DMA→GM 屏障，而作用于核内标量单元 D-Cache）；本卡据此区分 AIV 侧 DMA（`MTE2`/`MTE3`）零 `dcci` 与 AIC 侧标量轮询保留单缓存行 `dcci`（`SINGLE_CACHE_LINE, CACHELINE_OUT`）+ 64 周期退避降频的实测边界，避免高频 `dcci` 打爆 L2 一致性目录或误删 AIC `dcci` 导致读旧值挂死。
- [CrossCore 反压 flag 方向错致通算流水死锁](../compilation/crosscore_flag.md)：该卡排查 MC2 通算融合中 `CrossCoreSetFlag/WaitFlag` 反向反压导致的循环依赖死锁；本卡聚焦单对算子 `MIX` 启动税与双流零 Epoch 同步的选型与稳定性。

## 失效边界

- 以上延迟数值与 `+4.60–7.53 µs` FFTS+ 税绑定 Atlas A2（Ascend 910B4，20 AIC / 40 AIV，CANN 9.2.1）单对算子 `NPUGraph` 场景；其他 A2 子型号核数不同，空核底噪绝对值需重测。
- 当单次 `MIX` 启动内需要执行多轮 AIV↔AIC 交互（如迭代式 Attention / 整层 Persistent Kernel）时，固定启动税被多轮交接摊薄，本卡“首选双流 PDL”结论不再适用。
- Ascend 950（`arch35`）硬件通道（Cube→UB 直通）改变了跨核通信路径，未验证，不可直接外推。

## 坏实践

- 只看 `GetSystemCycle()` 核内耗时觉得 `MIX_V6` 快 `3.5 µs`，未测 `NPUGraph` 端到端墙钟就放弃双流 PDL。
- 在 20 个 AIC 核的等待循环里无退避紧循环调 `dcci`，导致并发 AIV 带宽暴跌；或把“AIV 侧零 `dcci`”误解为 AIC 标量轮询侧也取消 `dcci`，导致标量 D-Cache 缓存旧标志值而挂死。
- 仅测 1 次单步执行就认为 GM 同步标志正确，或机械照搬字面 `N < 320` 裁剪用例而未按实际 `N < num_aic * tile_n` 覆盖空闲核边界与 50 次原地覆写图回放验收。

## 误诊

- 初期将双流并行下 `RMSNorm` AIV 耗时飙升至 `21.6–24.0 µs` 误判为 HBM 带宽被 AIC 权重预取抢占；改为 AIV 零 `dcci` 单次突发 + AIC 64 周期退避（权重预取量未减）后耗时立刻回落 `6–7 µs`，证实主因是 L2 一致性目录风暴而非纯 HBM 带宽争用。
