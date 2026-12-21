---
type: Runbook
title: "Ascend 950 BF16 注意力前向 PV K64 L0A 双缓冲、Q 滑窗预缩与 Reg::Or、四槽 Gather 及零溢出 modV 争抢"
description: "基于 Ascend 950DT（dav-c310 / arch35，32 AIC / 64 AIV，1650 MHz）CANN 9.2.0 实卡 9 臂单因子消融与 ABBA 验证（BF16 非因果 FlashAttention 前向 S=8192, D=128），给出四项定律：PV_K64_DB 的 p0_l0/p1_l0 双缓冲、独立 ub_q_slab 的 Q 预缩配合 Reg::Or、四槽 Gather，以及零溢出 modV 争抢的 aiv_scalar 代价。"
tags:
  - task.optimization
  - topic.performance.analysis
  - topic.implementation.pipeline
  - topic.memory
  - topic.programming_model.execution_model.simd
  - topic.compute.elementwise.type_conversion
status: draft
sources: []
created_at: "2026-11-30T23:05:00Z"
updated_at: "2026-12-10T03:51:00Z"
platforms:
  - "950"
---

# Ascend 950 BF16 注意力前向 `PV K=64` `L0A` 双缓冲、`Q` 滑窗预缩与 `Reg::Or`、四槽 `Gather` 及零溢出 `modV` 争抢

> **适用平台与实测范围**：Ascend 950DT（`Ascend950DT_9582`，`dav-c310` / `arch35`，`32` AIC / `64` AIV，`1650 MHz` 标称主频，`432.0 TFLOP/s` 16-bit 合同峰值 / `432.538 TFLOP/s` 物理峰值，理论 `PIPE_M` 下限 `2542.0 us`）、CANN `9.2.0`、AscendC (`-xasc`, `AscendC::Reg` `__simd_vf__`)。实测工作负载为 **BF16 非因果 FlashAttention 前向 `B=1, H=32, S=8192, D=128`**（`1,099,511,627,776` FLOPs，全量 `33,554,432` 元素通过官方 `ascend_mixed_precision.py` 冻结 `FP64` 金标校验）。
>
> **来源说明（2026-11-30）**：全部 `9` 臂受控单因子消融与 `18` 轮实卡运行（含 `3×` 交替 `ABBA` 验证、`18/18` P9+F8 同进程 DSO/ELF 绑定回执、`8/8` 裸核零回退 `msprof PipeUtilization`、`solve-bb-dag` 静态 ELF 分析与 `120/120` 9 管线对抗调度形式化校验）均来自独占物理卡闭环验证（`go01_q128_kv256_r7@b84fea51`，按治理规范以 `draft` 收录）。

## 适用场景

1. **BF16 注意力前向在 `BM128×BN256` 全双缓冲（见[BF16 注意力前向 Q128×KV256 基线](fa_fwd_bf16_q128_kv256_double_buffer_lead2_and_fixpipe_contention_950.md) `R4` `3040.8 us` / `R6` `2901.2 us`）之后，试图突破 CANN 9.2 原生性能（`2715 us / 93.74% MFU`）逼近 `PIPE_M` 物理极限（`2542 us`）**：需要同时消除 `PV` 单缓冲 `L1->L0A` 暴露停顿、`alpha` 环写与 `VLDU=10` 瓶颈、以及内循环 `524,288` 次 `VMUL(S, scale)`。
2. **在 CANN 9.2.0 `dav_3510` 上用 `AscendC::Reg::Cast` 将偶/奇两路 `FP32` 窄化并合入同一 `RegTensor<bfloat16_t>` 时触发 `kernel_reg_compute_vec_vconv_impl.h:536` `static_assert`（拒绝 `RegLayout::ONE + MaskMergeMode::MERGING`）**：需要零 `DeInterleave`、零 UB 往返的合法替代指令序列。
3. **重排紧凑 `__simd_vf__`（如 `online_softmax`）消除编译器 WAR 碰撞后，`solve-bb-dag` 显示 `vf_r232 == 0 B` 且静态跨度与模调度 `II` 大幅下降，但真机反而变慢 `+32..+39 us`**：需要用 `modulo_overlapped_peak_v_regs`（`modV`）识别零溢出 `dav-c310` VReg 体冲突阈值。

## 一、9 臂单因子实卡消融总览与因果归因

在独占 950DT 物理卡（CANN `9.2.0`，`W3R5` 洁净热 5 次均值，`8/8` 裸核无回退）上完成 `5` 个正交编译开关的 9 臂消融及 `3×` 交替 `ABBA` 复核（其中 `2` 次偶发外部干扰运行已标记并由洁净重测与交替 `ABBA` 替代）：

| 消融臂 | 开关 (`RING4, DEWAR, K64DB, UF3, QPRE`) | 洁净均值 (`us`) | `MFU (@432T)` | `aic_mac` (`ratio`) | `aic_fixpipe` (`ratio`) | `aiv_vec` (`ratio`) | `aiv_s (us)` | `online_softmax` `modV / span / II` | 精度 vs 冻结 `FP64` |
|---|---|---:|---:|---:|---:|---:|---:|---|---|
| `r6_ctrl` (`3×` ABBA) | `0,0,0,0,0` | `2901.20` | `87.73%` | `2663.2` (`0.918`) | `1367.7` (`0.471`) | `2770.4` (`0.957`) | `361.6` | `15 / 781 / 91` | `0.000115` (`0-ULP`) |
| `r7_k128_uf_clean` | `1,1,0,1,0` | `2904.53` | `87.63%` | `2665.1` (`0.918`) | `2888.6` (`0.995`) | `2736.4` (`0.946`) | `430.7` | `21 / 508 / 56` | `0.000115` (`0-ULP`) |
| `r7_no_ring4` | `0,1,1,1,0` | `2852.79` | `89.22%` | `2677.0` (`0.939`) | `2543.1` (`0.891`) | `2788.7` (`0.986`) | `362.3` | `21 / 508 / 56` | `0.000115` (`0-ULP`) |
| `r7_no_uf` | `1,1,1,0,0` | `2761.73` | `92.16%` | `2658.6` (`0.963`) | `1521.0` (`0.551`) | `2725.4` (`0.989`) | `432.0` | `21 / 508 / 56` | `0.000115` (`0-ULP`) |
| `r7_core` | `1,1,1,1,0` | `2761.48` | `92.17%` | `2656.9` (`0.962`) | `2535.9` (`0.918`) | `2725.0` (`0.989`) | `432.4` | `21 / 508 / 56` | `0.000115` (`0-ULP`) |
| **`r7_no_dewar` (`2×` ABBA, 0-ULP 胜出)** | `1,0,1,1,0` | **`2729.00`** | **`93.26%`** | `2649.9` (`0.971`) | `2564.5` (`0.940`) | `2691.4` (`0.989`) | `345.8` | **`17 / 667 / 76`** | **`0.000115` (`0-ULP`)** |
| `r7_qpre_no_uf` | `1,1,1,0,1` | `2650.17` | `96.04%` | `2604.0` (`0.983`) | `1584.0` (`0.598`) | `2589.3` (`0.984`) | `392.2` | `19 / 463 / 52` | `0.000141` (`PASS`) |
| `r7_full_qpre` (`3×` ABBA) | `1,1,1,1,1` | `2650.01` | `96.04%` | `2604.6` (`0.983`) | `2526.0` (`0.953`) | `2586.4` (`0.984`) | `391.9` | `19 / 463 / 52` | `0.000141` (`PASS`) |
| **`r7_qpre_no_dewar` (`3×` ABBA, 极速胜出)** | `1,0,1,1,1` | **`2610.10`** | **`97.51%`** | **`2578.8` (`0.988`)** | `2518.6` (`0.965`) | **`2560.8` (`0.986`)** | **`321.1`** | **`17 / 659 / 76`** | **`0.000141` (`PASS`)** |

**单因子净归因**：
- **`PV_K64_DB=1`**：**`-143.05 us`**（`r7_core` `2761.48` vs `r7_k128_uf_clean` `2904.53 us`，`0-ULP`）。
- **`Q_PRESCALE_SLAB=1`**：**`-119.58 us`** @ `DEWAR=0`（`2610.06` vs `2729.64 us`），**`-112.25 us`** @ `DEWAR=1`（`2649.23` vs `2761.48 us`）。
- **`RING4_GATHER_PV=1`**：**`-91.31 us`**（`r7_core` `2761.48` vs `r7_no_ring4` `2852.79 us`，`0-ULP`）。
- **`SOFTMAX_DEWAR=1`（负发现，已剪枝）**：**`+31.84 us`** @ `QPRE=0`（`2761.48` vs `2729.64 us`），**`+39.17 us`** @ `QPRE=1`（`2649.23` vs `2610.06 us`）。
- **`UNITFLAG3=1`**：`-0.25 us` @ `QPRE=0` / `+0.06 us` @ `QPRE=1`（`PV_K64_DB` 已将 AIC 同步隐藏在 `PIPE_M` 下，同时独立复现[S2 unitFlag=3U Fixpipe PMU 假饱和](s2_unitflag3_fixpipe_pmu_vf_unroll_vreg_and_cross_k2_persist_950.md)中的 `aic_fixpipe_ratio` PMU 挂载计数跳变 `0.551 -> 0.918` 与 `0.598 -> 0.953`）。

## 二、四项核心机理与工程配方

### 1. `PV K=64` `L0A` 双缓冲（`PV_K64_DB=1`，`-143.05 us`，`+0 B` L0A，`0-ULP`）

在 `BM128×BN256` 布局中，`Q`（`128×128` BF16 = `32 KiB`）永驻 `L0A[0..32 KiB)`，剩余 `L0A[32..64 KiB)` 仅 `32 KiB`。旧实现将 `PV`（`128×256 @ 256×128`）拆成 2 次 `K=128` 单缓冲（每次搬 `32 KiB` `P` 占满 `[32..64 KiB)`），导致第 2 拍 `PV(k=1)` 在 `M_MTE1 -> copy_l1_to_l0a(32 KiB) -> MTE1_M` 上将 `PIPE_M` 彻底停等 `~128–160 cyc/step`。

- **零额外 SRAM 破局**：把 `L0A[32..64 KiB)` 均分为 `p0_l0`（`16 KiB`, `128×64`）与 `p1_l0`（`16 KiB`, `128×64`），配置互斥事件 `p_l0a_ev0` 与 `p_l0a_ev1`；利用 `L0B` 上 `V` 的 `Catlass::layout::nZ(128, 128)` K 维半块切片 `b0_l0_lo/hi`、`b1_l0_lo/hi`（每块 `16 KiB`），按 `4` 次 `K=64`（`256 cyc` `Mmad` 远大于 `64 cyc` `16 KiB` `L1->L0A`）重叠执行：
  - `k=0`（`p0_l0 @ b0_l0_lo`, `init=true`, `uf=2U`）结束后立即预搬 `pq2 -> p0_l0`；
  - `k=1`（`p1_l0 @ b0_l0_hi`, `init=false`, `uf=2U`）期间完全隐藏 `pq2 -> p0_l0`，并提前 `512 cyc` 释放 `b0_l0`（`M_MTE1(l0b_ev0)`）再预搬 `pq3 -> p1_l0`；
  - `k=2`（`p0_l0 @ b1_l0_lo`, `uf=2U`）完全隐藏 `pq3 -> p1_l0`；`k=3`（`p1_l0 @ b1_l0_hi`, `uf=3U`）完成并直通 `Fixpipe(3U)`。
- **精度不变性**：`L0C` 累加粒度为 `K=16` 硬件指令，拆成 `4×K=64` 与 `2×K=128` 严格 **`0-ULP` 逐位一致**，单因子净降 **`-143.05 us`**。

### 2. `4 KiB` 滑窗 `Q_PRESCALE_SLAB` 与绕开 `vconv_impl.h:536` 的 `Cast(ZEROING) + Reg::Or<uint16_t>`（`-119.58 us`）

前述 `BM128×BN256` 基线的 `R2/R5` 曾证明：在 AIV 侧以单次 `32 KiB` 突发预乘整块 `Q` 虽削减 `aiv_vec` `-145..-171 us`，却与 `AIC Fixpipe` 争抢共享 UB/L1 端口导致 `aic_fixpipe +124 us`、端到端反慢。R7 用**空间隔离 + 时间错峰 + 合法指令配方**彻底扭转这一结论：

1. **零混叠滑窗错峰（消除 `+124 us` 端口冲突）**：分配独立 `4 KiB` `ub_q_slab`（总 UB `253,440 <= 253,952 B`，绝不与 `qk_ub` 混叠），将下一 `Q` 块（`128×128` BF16 = `32 KiB`）拆成 `8` 片 `16×128` BF16（每片 `4 KiB`，与 `ub_q_slab` 容量一致）分散在 `kv_tile == 1..8`由 AIV 经 `q_credit_flag / q_ready_flag` 平滑预缩并 `VSSTB(17)` 直写 `q_l1`，彻底摊平 UB/MTE3 脉冲峰值。
2. **CANN 9.2.0 `dav_3510/kernel_reg_compute_vec_vconv_impl.h:536` `static_assert` 绕行配方**：若试图对奇数通道使用 `{RegLayout::ONE, SatMode::NO_SAT, MaskMergeMode::MERGING, RoundMode::CAST_RINT}` 原地合入 `out0`，`bisheng` 会直接报错：
   `error: static assertion failed due to requirement 'SupportEnum<layoutMode, RegLayout::UNKNOWN, RegLayout::ZERO>()': current Cast api only supported MERGING Mode for RegLayout::UNKNOWN/ZERO on current device!`
   正确配方是偶/奇两路窄化均使用 `MaskMergeMode::ZEROING`（分别清零另一半 16-bit 通道），再用单条 `AscendC::Reg::Or<uint16_t>` 位或合并，实现 **0 `DeInterleave`** 单遍直出：

```cpp
// CANN 9.2.0 dav_3510 合法零 DeInterleave 偶/奇 FP32->BF16 合并范式
static constexpr AscendC::Reg::CastTrait kF32ToBf16EvenZero = {
    AscendC::Reg::RegLayout::ZERO, AscendC::Reg::SatMode::NO_SAT,
    AscendC::Reg::MaskMergeMode::ZEROING, AscendC::RoundMode::CAST_RINT};
static constexpr AscendC::Reg::CastTrait kF32ToBf16OddZero = {
    AscendC::Reg::RegLayout::ONE, AscendC::Reg::SatMode::NO_SAT,
    AscendC::Reg::MaskMergeMode::ZEROING, AscendC::RoundMode::CAST_RINT};

Cast<bfloat16_t, float, kF32ToBf16EvenZero>(out0, e0, all_f32);
Cast<bfloat16_t, float, kF32ToBf16OddZero>(out0_odd, o0, all_f32);
Or<uint16_t>(reinterpret_cast<RegTensor<uint16_t>&>(out0),
             reinterpret_cast<RegTensor<uint16_t>&>(out0),
             reinterpret_cast<RegTensor<uint16_t>&>(out0_odd), all_u16);
```

- **实测效果**：消除内循环 `524,288` 次 `VMUL(S, scale)`，不仅让 `aiv_vec` 下降 `-131.3 us`（`2692.1 -> 2560.8 us`），还将 `aic_mac` 同步压低 `-71.3 us`（`2650.1 -> 2578.8 us`，`aic_mac_ratio` 冲至 **`0.988`**），端到端净胜 **`-119.58 us`** 达 **`2610.10 us`（`421.25 TFLOP/s` / `97.512% MFU`）**，领先 CANN 9.2 原生 **`-104.90 us`**，距 `1650 MHz` 理论 `PIPE_M` 下限（`2542 us`）仅余 `68 us`。

### 3. 四槽 `row_max_ring[4]` + `Reg::Gather` 融合 `PV` 更新（`RING4_GATHER_PV=1`，`-91.31 us`，`0-ULP`）

- 在 `lead=2` 下，活跃窗口为 `{gstep, gstep-1, gstep-2, gstep-3}` 共 4 个互斥步；用 `row_max_ring[4]`（`-256 B` UB）替代原 `row_max` 原地覆写 + `alpha[3]` 环后，`online_softmax` 彻底省去 `126,976` 次 `VSTUI` + `7,936` 次 `VSTAI`，并直接删除 `1,984` 次 `PipeBarrier<PIPE_V>` + `finish_q128_kv256_alpha` VF 派发。
- 在 `pv_and_sum_update_q128_vf` 序言一次算完 `ExpSub(corr, prev_m, cur_m)` 与 `row_sum = row_sum * corr + tile_sum`，循环内借空闲 `VALU` 端口调用 `Reg::Gather<float, uint32_t>(f0/f1, corr, idx0/idx1)`（`idx0/idx1` 遵循 `arch35` 白名单以 `int32_t` 做 `Adds(..., 2)` 再重解释为 `uint32_t`，传 `0` 基通道号），把受 `VLDU` 主导的 `PV` 更新循环从 **`10 VLDU` 砍至 `8 VLDU`（`-20%`）**，单因子净省 **`-91.31 us`** 且 `0-ULP` 逐位一致。

### 4. 零溢出 `modV=19..21` VReg 体冲突陷阱（`SOFTMAX_DEWAR=1` 负对照，`+31.84..+39.17 us`）

- R6 静态 DAG 显示 `online_softmax` 存在 4 处编译器 WAR 寄存器复用（静态跨度 `781 cyc`、`II=91`）；`SOFTMAX_DEWAR=1` 通过将两行 `prev_max` 加载与 8 路分数加载全部前置并拆开 BF16 打包寄存器，使 `solve-bb-dag` 预测极具诱惑力：`vf_r232 = 0 B`（`max_peak_live_v_regs = 14`），静态 `span` 从 `667 -> 508 cyc`（`QPRE=0`）和 `659 -> 463 cyc`（`QPRE=1`），`modulo_ii_cyc` 从 `76 -> 56` 和 `76 -> 52`。
- **真机反演**：然而在 `dav-c310` 硬件上，拉长 `8` 路分数与两行 `prev_max` 活跃区间把 `online_softmax` 的**模重叠活跃 VReg（`modulo_overlapped_peak_v_regs` / `modV`）从 `17` 推高至 `21`（`QPRE=0`, `smsV 12->14`）与 `19`（`QPRE=1`, `smsV 11->14`）**，引发物理向量寄存器堆体冲突与记分牌停顿（`aiv_scalar_time +70.2..+86.3 us`、`aiv_vec_time +20.8..+33.0 us`），两套配置均稳定反慢 **`+31.84 us`** 与 **`+39.17 us`**。
- **工程判据**：不能仅凭 `vf_r232 == 0 B` 或 `solve-bb-dag` 静态 `span/II` 下降放行热点 VF 重排；当优化把热点循环 `modV` 推过 `>= 19..21`（相较 `modV <= 17` 的紧凑版本）时，必须真机单因子消融并淘汰退化臂。

## 验证信号

- **端到端硅上性能与交替 `ABBA` 复核（CANN `9.2.0`，`Ascend950DT_9582` 独占物理卡，`18/18` F8 绑定回执 PASS）**（来源平台：Ascend 950；证据等级：artifact_verified）：
  - 极速精度通过胜出臂 `r7_qpre_no_dewar`：`3×` 洁净 `ABBA` 均值 `[2610.058, 2610.257, 2609.981]`，总均值 **`2610.099 us`**（`421.253 TFLOP/s` / **`97.512% MFU` @ 432T**，较 `r6_ctrl` `2901.199 us` 快 **`-291.10 us`**，较 CANN 9.2 原生 `2715.0 us` 快 **`-104.90 us`**）。
  - 极速 `0-ULP` 胜出臂 `r7_no_dewar`：`2×` 洁净 `ABBA` 均值 `[2729.639, 2728.352]`，总均值 **`2728.996 us`**（`402.900 TFLOP/s` / **`93.264% MFU`**，较 `r6_ctrl` 快 **`-172.20 us`**）。
- **全量精度与形式化验证**（来源平台：Ascend 950；证据等级：artifact_verified）：
  - 冻结 `GOLD_FP64.pt` 官方 `ascend_mixed_precision.py` 全量 `33,554,432 / 33,554,432` 元素回放：`r7_qpre_no_dewar` **`PASS`**（`max_abs_error = 0.00014100`，`0` NaN/Inf，位于 `0.0078125` 动态 ULP 上限 `55×` 以内）；`r7_no_dewar` **`PASS`**（`max_abs_error = 0.00011525`，相对 R6/R4 逐位差异 `0 / 33,554,432`）。
  - 9 管线对抗调度形式化校验 `120/120` 零竞争/零死锁/零标志泄漏；静态 `solve-bb-dag` 证实全胜出与对照臂 `vf_r232 = 0 B`。

## 失效边界

1. **已测与未测范围**：全部结论仅在 **Ascend 950DT（`32` AIC / `64` AIV，`1650 MHz`）、CANN `9.2.0`、BF16 非因果 FlashAttention 前向 `B=1, H=32, S=8192, D=128`** 上完成实卡闭环验证；未在 `D != 128`（如 `64 / 256 / 512`）、因果/变长/GQA、MXFP8 前向或 CANN 9.3+ 上复测。
2. **`Q_PRESCALE_SLAB=1` 的精度语义与 UB 容量红线**：在 BF16 乘法前把 `sm_scale` 折入 `Q` 会引入正常的低位舍入路径差异（相对 R6/R4 并非 `0-ULP`，冻结 `FP64` `max_abs_error` 由 `0.00011525` 变为 `0.00014100`，仍远严于 `0.0078125` 门禁）；若业务要求与未预缩参考严格 `0-ULP` 逐位一致，必须关闭该开关使用 `r7_no_dewar`（`2729.00 us`）。此外启用后 UB 已达 `253,440 / 253,952 B`（仅余 `512 B`），且 `kv_tile == 1..8` 错峰方案要求每个 `Q` 块至少包含 `>= 5` 个 KV 分块（即 `S_kv >= 1280`），短序列需改用序言/更小步距同步。
3. **`Reg::Or<uint16_t>` 合并前提**：仅当偶/奇两路 `Cast<bfloat16_t, float>` 均显式使用 `MaskMergeMode::ZEROING`（保证非目标半槽恒为 `0x0000`）时，`Or<uint16_t>` 才严格无损等价于 `MERGING`；若某半槽遗漏 `ZEROING`，会产生脏比特位静默损坏。
4. **`modV >= 19` 争抢阈值的适用前提**：`SOFTMAX_DEWAR=1` 退化发生在 `VALU/VSFU` 高度饱和的 2 行展开 `online_softmax` 循环（`modV 17 -> 19..21`）；若循环受长延迟标量依赖主导且 `modV` 远低于 `16`，仍需真机消融判定，不可机械套用。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`BF16 FlashAttention forward PV_K64_DB L0A double buffering p0_l0 p1_l0 -143 us 97.5% MFU`、`Q_PRESCALE_SLAB 4 KiB ub_q_slab kv_tile 1..8 -119.6 us eliminates +124 us Fixpipe contention`、`kernel_reg_compute_vec_vconv_impl.h 536 static_assert RegLayout ONE MERGING ZEROING Reg Or uint16_t`、`RING4_GATHER_PV row_max_ring 4 finish_q128_kv256_alpha Reg Gather VLDU 10 to 8 -91.3 us`、`SOFTMAX_DEWAR modV 17 to 19 21 vf_r232 0 B VReg bank contention regression +31.8 +39.2 us`、`Ascend 950DT BF16 FA 2610.10 us 421.25 TFLOP/s beats CANN 9.2 native 2715 us by -104.90 us`

## 相关知识

- [Ascend 950 BF16 注意力前向 Q128×KV256 全双缓冲、lead=2 掩盖深度与 UB/Fixpipe 争抢](fa_fwd_bf16_q128_kv256_double_buffer_lead2_and_fixpipe_contention_950.md)：本卡基于的 `BM128×BN256` + `lead=2` 基线与 R2/R5 整块预缩 `+124 us` 争抢反例；本卡以 `4 KiB` 滑窗 `Q_PRESCALE_SLAB` + `PV K=64` 双缓冲 + `RING4_GATHER_PV` 将其从 `3040.8 us` 推至 `2610.10 us`（`97.51% MFU`）。
- [Ascend 950 MXFP8 FAG S2 unitFlag=3U Fixpipe PMU 假饱和、VF 展开 VReg 争抢与跨 K2 持久流水](s2_unitflag3_fixpipe_pmu_vf_unroll_vreg_and_cross_k2_persist_950.md)：揭示 `unitFlag=3U` `aic_fixpipe_ratio` PMU 挂载计数假象及 `dav-c310` 零溢出 VReg 争抢规律；本卡在 BF16 前向中独立复现二者并给出 `modV=17 -> 19..21` 量化判据。
- [Ascend 950 VF 寄存器 Gather 广播、S/dP 早释相变拐点与 MTE3 队头阻塞定律](vf_reg_gather_pack_sdp_only_phase_boundary_and_mte3_hol_blocking_950.md)：提供 `AscendC::Reg::Gather` 0 基通道索引契约，被本卡 `RING4_GATHER_PV` 迁移至 BF16 `PV` 更新循环实现 `VLDU 10 -> 8`（`-91.3 us`）。
- 内置知识库参考（`[built-in]`）：`ops/ascendc/runbooks/compilation/reg_cast_requires_explicit_zeroing_trait` 与 `ops/ascendc/runbooks/compilation/arch35_arange_adds_uint32_banned`（分别覆盖默认 `UNKNOWN` `CastTrait` 与 `arch35` `Adds` `int32_t` 白名单；本卡补充 CANN `9.2.0` `vconv_impl.h:536` `RegLayout::ONE + MERGING` 断言及 `ZEROING + Reg::Or<uint16_t>` 配方）。
