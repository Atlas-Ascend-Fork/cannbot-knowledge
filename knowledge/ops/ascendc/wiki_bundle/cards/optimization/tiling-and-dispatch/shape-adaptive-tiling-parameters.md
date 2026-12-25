---
title: tiling 参数按运行时 shape 与资源求解：核数不写死、容量按真实清单、hint 前置
summary: 核数、tile 尺寸、au 上限写死或用魔数推导会同时吃性能与正确性：小 shape 被 MatmulApiTiling 收进单核（totalBlock=1）、人为核数上限浪费一半核、UB 方程欠计让越界逃过判定。参数按运行时 shape、真实 buffer 字节清单与实测核数求解；GetTiling 的 singleN/singleM hint 必须前置，GetTiling 之后手改会触发 AIC trap 507014。
use_when:
  - host 打印或读 totalBlock 发现等于 1，远小于 AIC 核数，kernel 只在单核上跑
  - host tiling 里搜到 16384/sizeof(float) 一类魔数，或核数常量沿自别的芯片代次
  - 换了芯片后出现随机段错误，InitBuffer 按写死的 tile 常量分配
  - batch 大于 1 的算子想按总规模加 fan-out，不确定该不该再切
platforms: [950, a2]
exec_model: []
scope: [host]
tags: [domain/tiling, domain/kernel-launch, mechanism/ub-capacity, mechanism/launch-overhead, api/GetTiling, api/GetCoreMemSize, error/507014]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/cv_950/adaptive_tiling_params.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/cv_950/occupancy_adaptive_tile_and_core_cap.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/block_split_gate_keys_on_per_batch_starvation.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/host_tiling_magic_au_cap_ub_equation_rebalance.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/discovered/disc_x40.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p138_host_tiling_l0_capacity_guard.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/p_p51_lift_nblk_to_runtime_aiv_count_for_v220_portabil.md
---

# tiling 参数按运行时 shape 与资源求解：核数不写死、容量按真实清单、hint 前置

## 适用条件

- host 侧 tiling 参数与核数的求解代码（直调 ComputeTilingImpl、注册工程 TilingFunc、pybind launch 常量）。实测覆盖：950（CANN 9.1.0、9.2.0）上占用率反推块高与解除人为核数上限、魔数 au 与 UB 方程重解、按 per-batch 饥饿定 fan-out；a2 上 MatmulApiTiling 的 singleN/singleM hint 与 L0 容量查询；核数运行时化的结论覆盖 a2、a3、950。
- 只覆盖「参数怎么求」；kernel 内按参数怎么算、group 触发域等刻意保持原形态的分支不在本组来源内。

## 要点

**核数与 tile 常量一律运行时求，不写死。** launch 侧硬编码核数（如 nblk=56）换芯片就错：910C 有 80 到 96 个 AIV，910B 有 40 到 48，静态值低估浪费、超发付额外启动开销，计算轻的算子大 shape 平均掉 15% 到 30%。改成查询当前设备 AIV 数并缓存，查询失败回退安全默认值；快速替代（a3 专用 nblk=80）在一例逐元素算子上平均 0.48 到 0.60（约 +16%），但小 shape 会为琐碎 block 付启动开销。tile 常量按某代芯片 L0C 写死后，更小 L0 的芯片上 InitBuffer 溢出表现为随机段错误；运行时查询容量再降维：

```cpp
platform->GetCoreMemSize(CoreMemType::L0_A, l0aSize);
platform->GetCoreMemSize(CoreMemType::L0_C, l0cSize);
while (l0cSize > 0 && groupTile * kTileN * sizeof(float) > l0cSize) groupTile /= 2;
if (groupTile <= 0) groupTile = 1;
```

降维只在容量不满足时发生；device 侧 InitBuffer 布局与查询必须同源。

**MatmulApiTiling 的单核陷阱：hint 必须前置。** 小 shape 整块能塞进单核时，GetTiling 返回 singleCoreM=M、singleCoreN=N，totalBlock=1，整个 GEMM 只跑一个 AIC。修复是在调 GetTiling 之前设 `tilingApi.singleN`（或 singleM）hint，让 API 自洽重排 baseN/baseK/stepN/depthA1/depthB1，按 N 自动得到多 block。严禁 GetTiling 之后手工缩小 singleCoreM/N：依赖字段不重算会触发 AIC trap 507014。per-M 经验规则：M 不超过 64 走 N 切分 singleN=32；64 到 128 设 singleM=64；大于 128 设 singleM=M/4 并按 16 对齐。诊断入口是 host 读 totalBlock 是否小于核数。

**fan-out 的门控按 per-batch 饥饿，不按总规模。** batch 大于 1 的 shape 天然有 blockDim=batch 的并行，再切只会把每 block 约 1.7us 的 MatmulImpl setup 成本乘到更小的 tile 上：按总 MAC 大于等于 1M 定门的实测把 batch 大于 1 的 fp16/bf16 case 拉回退 0.09 到 0.17（profiler ratio），batch=1 的同类 case 则提升 0.306 到 0.977；按 per-batch MAC 大于等于 2M 定门则全部收益保留零回归。fan-out 拐点要实测扫出来（该类 1/2/4/8/16/32 块为 13.54/8.34/5.76/4.61/4.60/4.94us，拐点 16 块）；无论怎么切，tile 尺寸按 `base = align(ceil(dim/tiles))` 覆盖式求解，固定 base 配小 tiles 会静默丢列（fixed baseN=32 且 nTiles=1 时第 32 列之后未被计算）。

**UB 合法性方程按真实字节清单写。** 魔数推导的上限（如 `tileLimit = 16384/sizeof(float)`）既不反映 UB 容量也不反映核数均衡；方程项与设备实际分配清单对不上时欠计可达 16KB 量级（一例 buf 按错误口径计欠 16256B），足以让越界逃过判定。改法：方程每一项对应设备侧 InitBuffer 的实际调用并注明口径；au（每块行数）按 coreNum 均衡扫描求解，候选集取 2 的幂、16 的倍数与上界本身，排序键依次是最慢核行数上界 `Ceil(Ceil(A/au)/usedC)*au`、整除、au 大、用核多。一例融合算子仅改 host tiling，目标 case 从 24 核升到 48 核、1.79 倍；逐行搬运受限时这个 host-only 手段收益封顶约 1.8 倍，更高收益要叠加搬运侧手段。

**参数分档带精度边界。** host 按 shape 分布与 dtype 运行时分档（行块高、归约块深）时，kernel 必须运行时读参数推导缓冲尺寸，写死编译期常量会尺寸错配越界。归约块深不是纯容量问题：加深改变硬件并行累加顺序，低精度输入含极值或强相消时中间乘积溢出的符号随顺序随机翻转，表现为非确定性精度失败，存疑一律保守档；宽字节浮点 dtype 加深直接撑爆片上源缓冲。组内行数收窄后，矩阵乘行数、搬运行数、回写行数三处必须同值；自适应值须过分形对齐 guard。占用率侧的分档（baseM 按 `Align16(clamp(ceil(M/核数),16,64))` 反推，重算 mBlocks 与每核任务数）注意 per-tile 归约链有尺寸无关地板（实测约 0.42us/iter），收益不可按面积线性外推；满块 case 指令流必须恒等（逐 case |delta| 不超过 0.30%）；解除人为核数上限时同步上移守门阈值，否则门控形同虚设；加核前核对聚合带宽余量。

## 验证与边界

- 实测：950 上占用率反推与解除核数上限四例 1.75/1.15/1.06/1.04 倍（一例 113.75 到 64.94us）、魔数 au 重解 1.79 倍（CANN 9.2.0，coreNum=56）、per-batch 门控零回归；a2 上 singleN hint 前置多核化与 L0 容量查询（随机段错误消失来自跨芯片迁移场景描述）；nblk 运行时化在 910_93 上 1_GELU 平均 0.48 到 0.60。
- 失效条件：UB 方程保守口径（4B/元素）在实占更小的路径上偏保守，收紧到精确字节须重新核对全部调用方语义；改 au 后逐 case 对账 blockDim/tilingKey 零漂移（一例 17/18 与基线一致加 1 条预期内变化）；自适应候选集为稀疏集合，极端 A 值可能错过非 2 幂的最优整除解。
- 换芯片先确认：核数、L0/L1/UB 容量、MatmulApiTiling 对 hint 的重排行为。

## 来源与关联

- 来源：adaptive_tiling_params.md、occupancy_adaptive_tile_and_core_cap.md（`ops/ascendc/optimizations/ascendc_performance_strategy/cv_950/`），支持分档与占用率反推；block_split_gate_keys_on_per_batch_starvation.md、host_tiling_magic_au_cap_ub_equation_rebalance.md（`ops/ascendc/runbooks/performance/`），支持 per-batch 门控与 UB 方程重解；disc_x40.md（`contrib/ascendc/optimizations/evolution_strategies/discovered/`），支持 singleN/singleM hint 前置与 507014；p138_host_tiling_l0_capacity_guard.md（`contrib/ascendc/runbooks/performance/`），支持 L0 容量查询；p_p51_lift_nblk_to_runtime_aiv_count_for_v220_portabil.md（`ops/ascendc/optimizations/`），支持核数运行时化。
- 核数本身当优化变量的双向边界见 [分核先核对发射核数](activate-all-cores-partitioning.md)。
- Matmul 高阶 API 的固定开销消除见 [Matmul 高阶 API 先消固定开销再调旋钮](../compute-efficiency/matmulimpl-overhead-tuning-knobs.md)。
- host 侧 UB 预算的推导方法见 [host 侧 UB 预算怎么求](../../implementation/memory-layout/host-ub-budget-derivation.md)。
- UB 预算与实际分配对不上的故障形态见 [tiling 的 UB 预算与 kernel 实际分配对不上](../../debugging/runtime-faults/err-507035-tiling-ub-budget.md)。
