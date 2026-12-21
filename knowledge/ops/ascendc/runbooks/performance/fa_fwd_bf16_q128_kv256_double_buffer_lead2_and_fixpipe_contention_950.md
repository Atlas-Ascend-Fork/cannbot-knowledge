---
type: Runbook
title: "Ascend 950 BF16 注意力前向 Q128×KV256 全双缓冲、lead=2 掩盖深度与 UB/Fixpipe 争抢"
description: "基于 Ascend 950DT（dav-c310，32 AIC / 64 AIV）CANN 9.2.0 实卡 msprof 消融（BF16 非因果 FlashAttention 前向 S=8192, D=128），给出四项工程准则：BM128xBN256 使 Q 永驻 L0A 且 L0C 中 QK/PV 无混叠、lead=2 是掩盖在线 Softmax 的必要深度、单次精确 Div(1/row_sum) 配寄存器驻留融合尾声 VF，以及 Fixpipe 争用边界。"
tags:
  - task.optimization
  - topic.performance.analysis
  - topic.implementation.pipeline
  - topic.memory
  - topic.programming_model.execution_model.simd
status: draft
sources: []
created_at: "2026-11-30T03:48:00Z"
updated_at: "2026-12-10T03:51:00Z"
platforms:
  - "950"
aliases:
- epilogue_scale_cast_q128_vf
---

# Ascend 950 BF16 注意力前向 Q128×KV256 全双缓冲、lead=2 掩盖深度与 UB/Fixpipe 争抢

> **适用平台与实测范围**：Ascend 950DT（`Ascend950DT_9582`，`dav-c310` / `arch35`，`32` AIC / `64` AIV，`~1644 MHz` 实测时钟）、CANN `9.2.0-B050`、AscendC (`-xasc`, `AscendC::Reg` `__simd_vf__`)。实测工作负载为 **BF16 非因果 FlashAttention 前向 `B=1, H=32, S=8192, D=128`**（`1,099,511,627,776` FLOPs，`432.0 TFLOP/s` 16-bit 合同峰值，全量 `33,554,432` 元素 `ascend_mixed_precision.py` 对比 FP64 冻结金标）。
>
> **来源说明（2026-11-30）**：五组受控消融（R1–R5）源码、冷编译回执、原始 `msprof --aic-metrics=PipeUtilization` 双表及冻结金标精度报告均来自独占实卡闭环验证（脱敏归档分支 `go01/fa-r14-q128-kv256-20261130` 提交 `465836f9c`；本卡按治理规范以 `draft` 收录）。

## 适用场景

- Ascend 950DT 16-bit（BF16/FP16）FlashAttention 前向自研 AscendC 内核在 `BM=256×BN=128` 分块下陷入 `VECTOR_PIPE_V_BOUND`（`aiv_vec > 80%`、`aic_fixpipe` 偏高、`L0A` 被 64 KiB `Q` 占满导致 `Q` 与 `P` 反复重载）。
- 需要同时满足零 GM 工作区、零寄存器溢出（`vf_r232 == 0 B`）、极严 BF16 混合动态 ULP 精度，以及超过 `80%` 实测 MFU。

## 五组实卡消融对照与硬件规律

所有实验在同卡同镜像（`W3R5` 热 5 次均值、`8/8` 裸核零额外 copy、全量 `33,554,432` 元素通过 `ascend_mixed_precision.py`）下完成：

| 候选版本 | 架构 / 改动变量 | 耗时 (`us`) | `MFU (@432T)` | `aic_mac (us)` | `aiv_vec (us)` | `aic_fixpipe (us)` | `max_abs_err` | 结论 |
|---|---|---:|---:|---:|---:|---:|---:|---|
| 原 R4 基线 (`BM256×BN128`) | 64 次 KV 循环，Q 占满 64K L0A | `4492.89` | `56.65%` | `2840.6` | `3872.7` | `1910.0` | `0.000758` | 严重 `PIPE_V` 瓶颈 |
| **GO01 R1 (`BM128×BN256`)** | Q 永驻 `L0A[0..32K]`，双缓冲 `QK/PV UB`，三缓冲 `P L1`，无混叠 `L0C` | **`3091.43`** | **`82.33%`** | `2680.2` | `2813.1` | `1355.9` | **`0.000115`** | **一击提速 `1.453x`** |
| GO01 R2 (消融) | 任务头 AIV 预乘 Q 写 `q_l1` + 重排 L0B | `3123.00` | `81.50%` | `2679.3` | `2642.2` | `1479.8` | `0.000141` | `aiv_vec -171 us` 但 `q_ready` + `fixpipe +124 us` 反慢 |
| GO01 R3 (消融) | 改为 `lead = 1`（单步流水延迟） | `4008.77` | `63.49%` | `2807.2` | `2801.7` | `1336.9` | `0.000115` | **反证 `lead = 2` 必要**（`+968 us` 阻塞） |
| **GO01 R4 (最优)** | R1 + 单次 `Div(1/sum,64)` 融合尾声 VF + 提前 `p_ready` + 去 `PipeBarrier<PIPE_ALL>` + 去 `%3` | **`3040.79`** | **`83.70%`** | `2681.8` | `2787.7` | `1361.0` | **`0.000115`** | **帕累托最优（`1.478x`）** |
| GO01 R5 (消融) | R4 + 跨任务流水在 `step==32` 后台预乘下个 Q 写 `q_l1` | `3053.15` | `83.36%` | `2679.4` | `2642.4` | `1484.7` | `0.000141` | 证明 `+124 us` 为 UB/Fixpipe 硬件端口争抢 |

### 核心机制拆解

1. **为什么 `BM=128, BN=256` 完胜 `BM=256, BN=128`**：
   - 将 KV 循环数从 `64` 减半为 `32`，直接把 `PV Fixpipe`、在线 Softmax 归约（`ReduceMax/ReduceSum`）、`alpha` 计算与 `PV` 向量累加频次全部砍半（`aiv_vec`: `3873 -> 2788 us`，`aic_fixpipe`: `1910 -> 1361 us`）。
   - 精确装入全片上 SRAM（**0 GM 工作区**）：`L1 = 491,520 <= 524,032 B`（`Q 32K + 2×K 128K + 2×V 128K + 3×P 192K`）、`L0A = 65,536 B`（`Q` 永驻 `[0..32K]`，`P` 半块流经 `[32..64K]`）、`L0B = 65,536 B`（双缓冲）、`L0C = 196,608 <= 262,144 B`（`QK 128K` 与 `PV 64K` 彻底无混叠）、`UB = 248,832 <= 253,952 B`（双缓冲 `QK UB 128K` + 双缓冲 `PV UB 64K` + 17 行奇数步距无 bank 冲突 `P` 暂存 `17K`）。
   - 32 核按步长 `32` 遍历 `2048` 个任务，使全部 32 核同步锁定在同一个 Head 上（每 Head `K+V = 4 MiB` 完整驻留 `128 MiB` L2）。
2. **`lead = 2`（`p_ring = 3`）的硬件掩盖约束**：
   - 在 `BN=256` 下，单步 `QK` 仅约 `0.65 us`，不足以掩盖单步在线 Softmax + `P` 写回 L1（`~1.1 us`）；`lead = 1`（R3）使 AIC 每步都在 `p_ready` 处干等，退化 `+968 us`。必须使用 `lead = 2`（`QK[s]` + `PV[s-2]` 共 `~1.3 us` 掩盖 `Softmax[s-1]`）并配三缓冲 `P L1`。
3. **融合寄存器尾声 + 零任务间 `PipeBarrier<PIPE_ALL>`（R4 净省 `50.64 us`）**：
   - 尾声只对 `64` 个行和做一次精确 IEEE FP32 `AscendC::Div(inv_sum, ones, row_sum, 64)`，再进单个 2 行展开的 `__simd_vf__` 完成 `accum * inv_sum -> Cast BF16 -> DeInterleave -> StoreAlign`，零寄存器溢出（`vf_r232 = 0 B`, `V_peak = 15/32`），且仅在 123 个舍入平局位差 1 个 BF16 ULP（对冻结 FP64 金标最大误差保持 `0.00011525`）。
   - `CrossCoreSetFlag<0x2, PIPE_MTE3>(p_ready)` 提前到 `finish_q128_kv256_alpha` 之前发，并行释放 AIC；将 `FIX_M` 信用改为跨 64 任务持久化并移除任务末 `PipeBarrier<PIPE_ALL>()`，让 AIC 在 AIV 执行尾声时提前预取下一任务的 `Q/K[0]/V[0]`。
4. **UB/Fixpipe 并发端口争抢反例（R2/R5 教训）与 Roofline `PIPE_V` 校准**：
   - 在 AIV 侧加载并预乘 `Q`（虽省去内循环 `524,288` 次 `Mul(scale)` 让 `aiv_vec` 降 `145–171 us` 至 `2642 us`），无论放在任务头（R2）还是 `step==32` 后台流水（R5），均使 `aic_fixpipe` 恒定上涨 `+124 us`（`1361 -> 1485 us`），原因是 `aiv_mte2 + aiv_mte3(q_zn_ub -> q_l1)` 与 AIC `Fixpipe` 争抢共享 UB/L1 端口。
   - **Roofline 模型卡校准观测**：本实测证实 Ascend 950DT 上自研 AscendC `fa_fwd_bf16`（FP32 在线 Softmax + BF16 Pack）的真实 `PIPE_V` 代价约为 **`0.645–0.681 us / 128×128_quad`**（`2.642–2.788 ms / 4096 quads`），远高于旧硬编码 `else` 分支 `0.300 us/quad`（`1.229 ms`）；该差异已整理为待验证 Roofline 差异审计记录（因 R4 运行未采集双份 `npu-smi` 物理遥测快照，暂不满足 Gate-1 晋升条件，且 solver 尚缺 `fa_fwd_bf16_vec_base_us_per_quad` 参数键）。

## 验证信号

- **5 臂实卡 `msprof PipeUtilization` 消融闭环**：在独占 `Ascend950DT_9582`（`32` AIC / `64` AIV，`~1644 MHz`，CANN `9.2.0-B050`，`W3R5` 热 5 次均值、`8/8` 裸核零额外 copy）上，`BM128×BN256` 最优臂 `R4` 达成 **`3040.79 us`（`83.70% MFU` @ 432T，较 `BM256×BN128` `4492.89 us` 提速 `1.478x`）**；反例 `R3`（`lead=1`）退化至 `4008.77 us`（`+968 us`），`R2`/`R5`（整块 AIV 预乘 `Q` 写 `q_l1`）恒定使 `aic_fixpipe` 上涨 `+124 us`（来源平台：Ascend 950；证据等级：artifact_verified）。
- **全量精度与零溢出验证**：全量 `33,554,432` 元素通过官方 `ascend_mixed_precision.py` 冻结 `FP64` 金标校验，`R4` `max_abs_err = 0.00011525`、`0` NaN/Inf；融合尾声 `__simd_vf__` 零寄存器溢出（`vf_r232 = 0 B`，`V_peak = 15/32`）（来源平台：Ascend 950；证据等级：artifact_verified）。

## 失效边界

- **已验证边界**：仅在 `Ascend950DT_9582`（32 AIC / 64 AIV）、CANN `9.2.0-B050`、**BF16 非因果 `B=1, H=32, S=8192, D=128`**、AscendC (`-xasc`) 环境下完成实卡闭环验证。
- **未验证 / 不适用范围**：
  - `D != 128`（如 `D = 64` 或 `D = 256`、`MLA D = 512`）会破坏 `L0A/L0B/L0C/UB` 容量平衡，**不可直接套用** `BM128×BN256` 常量布局。
  - **因果掩码（Causal）或变长/GQA** 会改变有效 KV 块数与核心负载均衡，需要补充三角跳过与波次均衡策略。
  - **8-bit（MXFP8/HiF8）前向** 的 Cube 算力翻倍（`865 TFLOPS`），`PIPE_V` 相对更长，不能直接套用 BF16 的 `aiv_vec / aic_mac` 比例结论。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`BF16 FlashAttention forward Q128 KV256 Ascend 950DT 83.7% MFU`、`BM128xBN256 vs BM256xBN128 L0A pinned Q disjoint L0C`、`lead=2 p_ring=3 vs lead=1 softmax hide depth stall`、`epilogue_scale_cast_q128_vf Div 64 fused register epilogue`、`AIV Q prescale UB Fixpipe port contention +124 us`、`fa_fwd_bf16 PIPE_V 0.645 0.681 us per quad calibration`

## 相关知识

- [Ascend 950 BF16 注意力前向 PV K64 L0A 双缓冲、Q 滑窗预缩与 Reg::Or、四槽 Gather 及零溢出 modV 争抢](fa_fwd_bf16_pv_k64_l0a_db_q_prescale_slab_ring4_and_modv_cliff_950.md) — 在本卡 `BM128×BN256` + `lead=2` 基线（`3040.8 us`）上，用 `PV K=64` `L0A` 双缓冲、`4 KiB` 滑窗 `Q` 预缩（消除本卡 `R2/R5` `+124 us` 端口争抢）与四槽 `Gather` 进一步推进至 `2610.10 us`（`97.51% MFU`）。
- [Ascend 950 Fixpipe 原子上限、互质错位与 VF 缓存悬崖](fixpipe_vs_mte3_atomic_ceiling_coprime_l2_swizzle_and_vf_icache_cliff_950.md) — 若忽略 `AIV MTE3` 与 `AIC Fixpipe` 的共享端口争抢规律，尝试将 `Q` 预乘卸载到 AIV 会重蹈 R2/R5 `+124 us` 退化覆辙。
