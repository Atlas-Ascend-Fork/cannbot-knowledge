---
type: Runbook
title: "Ascend 950 MXFP8 FAG S2 VF #2 无分支量化与 8 块 VSSTB(33U)、Track B Q 预缩及 RCMS 因果相变拐点"
description: "基于 Ascend 950DT（dav-c310 / arch35，32 AIC / 64 AIV，1650 MHz 锁频）CANN 9.2 实卡双阶段消融（R38a 四臂与 R38b Track B x RCMS 2x2 矩阵，MXFP8 FlashAttentionGrad S2，D=128），给出零 ABI 的 VF #2 PlainScaleBits 压缩配 VLOOPv2 与 VSSTB(33U) 写出、Track B Q 预缩适用边界及 RCMS 因果相变拐点。"
tags:
  - task.optimization
  - topic.performance.analysis
  - topic.implementation.pipeline
  - topic.programming_model.execution_model.simd
  - topic.memory
  - topic.precision
status: draft
sources: []
created_at: "2026-11-30T13:55:00Z"
updated_at: "2026-12-10T03:51:00Z"
platforms:
  - "950"
aliases:
- QFAG_S2_CROSS_K2_GQA_GATE
---

# Ascend 950 MXFP8 FAG `S2` `VF #2` 无分支量化与 8 块 `VSSTB(33U)`、Track B `Q` 预缩及 `RCMS` 因果相变拐点

> **适用平台与实测范围**：Ascend 950DT（`Ascend950DT_9582`，`dav-c310` / `arch35`，`32` AIC / `64` AIV，`1650 MHz` 锁频控温）、CANN `9.2`、AscendC (`-xasc`, `__simd_vf__` + `FixpipeParamsC310<CO2Layout::ROW_MAJOR>`)。实测工作负载为 **MXFP8 `FlashAttentionGrad` `S2` 反向核（`D = 128`，已开启 `unitFlag=3U` + `VF2_REGPACK` + 跨 `K2` 持久流水）**，覆盖 `qwen_32k_h16_causal`（`1×16×32768×128`）、`qwen_32k_h32_causal`（`1×32×32768×128`）、`wan_32760_h5_unmasked`（`1×5×32760×128`）、`gqa_32k_16x2_causal`（`tG = 8`）及 `6` 组边缘/尾块精度形状与 `4` 场景 `P256 > 464.0f` NaN 压力门禁。
>
> **来源说明（2026-11-30）**：源码实现取自 `mxfp8-fa-fag` 分支 `go01/r38a-s2-vf2-compress@05f1845ef`（父提交 `a6b38ffa3`）与 `go01/r38b-s2-track-b-qscale-rcms@ed45ab521`；全量 `1650 MHz` `4` 臂与 `2×2` 矩阵 `msprof`/`msopprof`/`ABBA` 计时、静态 `solve-bb-dag` 报告、`14/14` 精度与 NaN-witness 门禁及独立 `aclnnMuls` 端到端预缩开销均来自独占实卡实测（按治理规范以 `draft` 收录）。

## 适用场景

1. **在不增加活跃 VReg（规避 `dav-c310` 20→22 VReg 端口争抢）且零 ABI 改动前提下进一步压缩 `VF #2` 量化打包循环**：将 `VF #2` 的 `PlainScaleBits` 分支提取链和双循环 `VSSTB(65U)` 重构为 11-VALU 无分支算术 + `(r, r+32)` 单循环 8-DataBlock `VSSTB(33U)`，同时防止共享 `S1` 路径因 `DS_TILE_ROW_BYTES` 变化（`8,320 -> 8,448 B`）产生静默布局错位。
2. **当 `aiv_vec` 与 `aic_fixpipe` 仍紧咬在 `~17 ms`、需要用零 ABI 运行期开关把 `PIPE_V` 彻底压到 `PIPE_FIX` 下方并评估真实端到端净收益**：通过 `metadata[3] == 1` 引入 Track B `Q_tilde = Q * scale` + Phase 2 AIV FP32 `dQ * scale`，精确扣除独立 `aclnnMuls` 预缩代价并在 Ring CP2 复用路径上摊销。
3. **在已启用 `unitFlag=3U` 与跨 `K2` 持久流水的现代 `S2` 基线上决定是否重开 `R26ab` `RCMS`（`Mode-4 {14, 11}` + `dV0/dV1` 奇偶拆分 + `qtL1/Next2` MTE2 解耦）**：定量区分非因果全注意力（`WAN` 翻正净胜）与因果三角注意力（`H16/H32/GQA` 仍净亏）的相变边界。

## 一、`VF #2` 11-VALU `PlainScaleBits` + `(r, r+32)` 8 块 `VSSTB(33U)` 与 `8,448 B` `S1/S2` 同步（R38a）

### 1. 零 VReg 增压破除 `mii_rec = 14 -> 1` 与 `arch35` `int32_t` 白名单约束

在 `R37b` 基线（`b0_base`）中，`VF #2`（`S2FastSquareScalePackAndCast64x128VF`）包含 `25-VALU` 的 `expU/mantU/incU` 位提取分支链，以及两个 `trip = 16`、`stride = 65 DB` 的循环（每迭代受跨迭代递归链锁死在 `mii_recurrence_cyc = 14`、`VALU = 12`、`VSTU = 2`，静态动态跨度 `637 cyc`）。R38a 在**零额外 VReg（`peak_live_v_regs` 维持 `11`，全 ELF `max_peak_live_v_regs = 20`，`vf_r232 = 0 B`）**前提下实施两项无损重构：

1. **Cut A5 — 11-VALU 无分支 `PlainScaleBits`（`QFAG_S2_FAST_PLAIN_SCALE=1`）**：因 `vmax = ReduceMax(Abs(dS)) * (1/448.0f)` 符号位恒为 `0`，对全部有限与 `+inf` 值均有 `tmpU + 0x007FFFFF <= 0x7FFFFFFF = INT32_MAX`（零有符号溢出），`NaN`（`> 0x7F800000U`）由 `Select` 无条件覆盖为 `255U`。因 `arch35`（`dav-c310`）的 `Adds` / `Mins` `SupportType` 白名单拒绝 `uint32_t`，**必须将 `tmpU` / `encU` 重解释为 `(RegTensor<int32_t>&)`** 实例化 `Adds` 与 `Mins`：

```cpp
// R38a Cut A5: 11-VALU bit-exact PlainScaleBits (int32_t view avoids arch35 uint32_t static_assert)
Compares<uint32_t, CMPMODE::LE>(tiny, bits, 0x00400000U, allU);
Select(tmpU, zeroU, bits, tiny);
Adds((RegTensor<int32_t> &)tmpU, (RegTensor<int32_t> &)tmpU, (int32_t)0x007FFFFF, allI);
ShiftRights(encU, tmpU, (int16_t)23, allU);
Mins((RegTensor<int32_t> &)encU, (RegTensor<int32_t> &)encU, (int32_t)254, allI);
Compares<uint32_t, CMPMODE::GT>(isNan, bits, 0x7F800000U, allU);
Select(encU, c255U, encU, isNan);
Sub(invU, c254U, encU, allU);
ShiftLefts(invU, invU, (int16_t)23, allU);
Compares<uint32_t, CMPMODE::EQ>(at254, encU, 254U, allU);
Select(invU, cSubnormal, invU, at254);
```

2. **Cut A6 — 单循环 `(r, r+32)` `DeInterleave<uint8_t>` + 8-DataBlock `VSSTB(33U)`（`QFAG_S2_VF2_DUAL_ROW_VSSTB=1`）**：将双 `trip=16` 循环合并为单 `trip=32` `VLOOPv2`，每迭代同时处理 `(r, r+32)` 两行：先用 `2× DeInterleave<uint16_t>` 压缩相邻列，再经 `1× DeInterleave<uint8_t>` 合并为单个 `256 B`（`8` 个 32B DataBlock）输出寄存器，以单条 `StoreAlign<fp8_e4m3fn_t, DATA_BLOCK_COPY, POST_MODE_UPDATE>(dsOutPtr, q0, 33U, 1U, maskB8_256)` 写出（`VSSTB` 次数减半 `64 -> 32`，每块净减 `32` 条 VALU）。`solve-bb-dag` 证实 `VF #2`（`0x6b500`）由 `113 -> 78` 字（`-35` 字），**`mii_recurrence_cyc 14 -> 1`**、`modulo_ii_cyc 14 -> 11`、`hierarchical_dynamic_span_cyc 637 -> 493 cyc`（`-144 cyc / -22.6%`），`peak_live_v_regs` 严格保持 `11`（`0` 增量）。
3. **关键耦合契约 — `8,448 B` UB 块布局与共享 `S1` 路径强制同步（`05f1845e`）**：`8` 半块 × `33 DB` × `32 B` 使单块 `DS_TILE_ROW_BYTES` 从 `8,320 B` 增至 **`8,448 B`**（半块 `QFAG_S2_DS_HALF_SLAB_BYTES = 4,224 B`，总 UB 精确贴合 `253,952 / 253,952 B`；R37b 尾声 `bf16Slot1` 偏移同步移至 `stageBf16[8448U]` = `16,896 B`，保持 256B 对齐且与 `qi=0` `dsSlabAll[0..1]` 100% 不相交）。任何复用了 `S2RunSingleTileVfR8` 的共享 `S1` 路径（`qfag_s1_stationary_mxfp8.h`）**必须同步更新为 `DS_TILE_ROW_BYTES = 8,448 B` 并改调 `S2CopyDsSlabToL1Sq` / `S2CopyDsSlabToL1Kv`**（两发 `4 × 32 DB` 半块搬运），否则会按旧 `8,320 B` 单发 `cpSlab256/128` 静默读错半块布局！两个数的构成是可推导的：旧布局每段 `64 + 1 = 65 DB`（`4` 段，各含 `1` 个 `32 B` 防 bank 冲突填充 ⇒ 填充合计 `4 × 32 = 128 B`），拆成 `(r, r+32)` 双行后每段 `32 + 1 = 33 DB`（`8` 段 ⇒ 填充合计 `8 × 32 = 256 B`），故 UB 占槽从 `8,192 + 128 = 8,320 B` 变为 `8,192 + 256 = 8,448 B`——**有效载荷两边都是 `8,192 B`（即 `64 × 128 × 1 B` FP8 瓦片），增量全部来自填充**；`VSSTB` 的 `65U` / `33U` 本身就含那 1 块填充。搬运侧 `S2CopyDsSlabToL1Sq/Kv` 用 `srcStride = 1 DB` 跳过 `8 × 32 = 256 B` 填充、只搬 `8,192 B` 有效载荷。

### 2. R38a `1650 MHz` 4 臂消融实测与 `b1_gqagate` 负结果

| R38a 消融臂（`1650 MHz` 独占 NPU） | H16 `msopprof` (`us`) | H16 `aiv_vec` (`us`) | H16 `msprof` (`us`) | H32 `msprof` (`us`) | WAN `msprof` (`us`) | GQA `msprof` (`us`) | 判定 |
|---|---:|---:|---:|---:|---:|---:|---|
| `b0_base`（R37b 基线） | `17,153.1` | `14,411.4` | `17,489.7` | `36,388.8` | `10,520.7` | `17,643.5` | 基线 |
| `b1_gqagate`（`enableCrossK2Persist=(tG==1U)`） | `17,146.6` (`-6.4`) | `14,410.9` | `17,482.2` | `36,349.8` | `10,517.3` | **`17,677.3` (`+33.8`)** | **负发现**：运行期关 GQA 持久反而丢 `MTE2` 预取（ABBA `+101.3 us`） |
| `b2_plainscale`（仅 Cut A5） | `17,148.3` (`-4.8`) | `14,344.3` (`-67.1`) | `17,512.5` | `36,466.9` | `10,491.6` | `17,665.1` | 仅降矢量未减 `VSSTB` |
| **`b3_full`（A5 + A6 胜出）** | **`17,070.9` (`-82.1`)** | **`14,348.4` (`-63.0`)** | **`17,437.3` (`-52.4`)** | **`36,334.2` (`-54.6`)** | **`10,451.0` (`-69.7`)** | **`17,556.6` (`-86.9`)** | **保留**：4 形状全胜，GQA 恢复至低于 R37a 胜出臂 |

## 二、Track B 零 ABI `Q_tilde = Q * scale` 与 Phase 2 AIV FP32 `dQ` 缩放（R38b）

### 1. 代数恒等变换、零 ABI 契约与精度保真

在 `R38a` 之后，`VF #1` 内部每块仍执行 `4× VMULS(S, softmaxScale)`（`-128` VALU ops/tile）。R38b Track B（`QFAG_S2_TRACK_B_QSCALE=1`）利用注意力梯度代数恒等式实现零 ABI 运行期按需开启：

1. **零 ABI 协议**：复用已存在 `metadata` 张量的第 4 个 `int32` 字（`metadata[3] == 1`）；当 `metadata == nullptr` 或 `metadata[3] == 0` 时完全走原路径，保证存量调用方 **`0-ULP` 逐位向后兼容**。
2. **前向预缩与核内消除**：调用方预计算 `Q_tilde = Q * softmaxScale`（`prescale_q_for_track_b`，在 Ring CP2 两步链路上仅 Step 0 执行一次，Step 1 经 `pre_qdo_cache` 零额外开销复用）。于是核内 `S = Q_tilde @ K^T` 已经自带 `softmaxScale`，`VF #1` 彻底删去 `4× VMULS(S, scale)`（保留全部 `4× Mins(x, 448.0f)` 防 `E4M3FN NaN`）。
3. **无额外代价的 `dK` 与全 23-bit 精度的 `dQ`**：核内保持 `dS_unscaled = P256 * ((dP - D)/256)`，则 `dK = dS_unscaled^T @ Q_tilde` 自动精确携带 `softmaxScale`（`0` 额外指令）；而 `dQ = (dS_unscaled @ K) * softmaxScale` 推迟至 Phase 2 AIV 尾声、在 `FP32 -> BF16` 转换前做单次 `Muls(currFp, softmaxScale)`，以全 FP32 23-bit 尾数精度完成缩放（全 10 形状 BF16 cosine `0.997234–0.998647` 与 FP64 `rel_l2` 均持平或略优于基线）。

### 2. `arm_10_tb_only` 首次突破 `17.0 ms` 与诚实端到端预缩核算

- **纯核硅上突破（`arm_10_tb_only` vs `arm_00_r38a` & `r37a_base`）**：
  - `qwen_32k_h16_causal` `msopprof`：**`16,988.8 us`**（`-88.9 us` vs `arm_00_r38a` `17,077.7 us`，**`-405.3 us / -2.33%`** vs `r37a_base` `17,394.1 us`）；**`aiv_vec` 骤降 `-792.7 us`**（`14,345.9 -> 13,553.2 us`，`aiv_vec_ratio 0.840 -> 0.799`），首次将 `PIPE_V` 彻底清出关键路径，暴露 **`aic_fixpipe = 16,133.4 us`（`95.0%`）** 为剩余绝对物理墙（`aic_cube = 12,759.7 us`）。
  - 全形状 `msprof` 实测：`H16` **`17,209.5 us`**（`-230.6 us`）、`H32` **`35,801.3 us`**（`-658.7 us`）、`WAN` **`10,347.5 us`**（`-113.0 us`）、`GQA` **`17,386.1 us`**（`-187.6 us`）；`ABBA` H16 中位 `17.7394 ms`（`-246.1 us / -1.37%`，最优 `17.3977 ms`）。
- **诚实 E2E 预缩核算（独立 `prescale_q_for_track_b` `aclnnMuls` 20 次中位）**：

| 形状（`1650 MHz` `msprof`） | `Q` 字节数 | 核内收益 (`arm_10 - arm_00`) | 独立 `aclnnMuls` (`msprof` / `event`) | **单块诚实 E2E 净收益** | Ring CP2 Step 1（缓存复用） |
|---|---:|---:|---:|---:|---:|
| `qwen_32k_h16_causal` | `134.2 MB` | `-230.6 us` | `93.1 us` / `110.1 us` | **`-137.5 us`** | `-230.6 us` |
| `qwen_32k_h32_causal` | `268.4 MB` | `-658.7 us` | `180.0 us` / `197.8 us` | **`-478.7 us`** | `-658.7 us` |
| `wan_32760_h5_unmasked` | `41.9 MB` | `-113.0 us` | `15.6 us` / `37.2 us` | **`-97.4 us`**（`RCMS=1` `-131.6 us`） | `-113.0 us` |
| `gqa_32k_16x2_causal` | `134.2 MB` | `-187.6 us` | `93.3 us` / `108.4 us` | **`-94.3 us`** | `-187.6 us` |

## 三、后 `unitFlag=3U` 时代 `Track B × R26ab RCMS` `2×2` 协同与因果/非因果相变边界

在 R38b 中，我们以正交 `2×2` 矩阵（`Track B ∈ {0,1} × R26ab RCMS ∈ {0,1}`，且严格遵守[S2 unitFlag=3U 契约](s2_unitflag3_fixpipe_pmu_vf_unroll_vreg_and_cross_k2_persist_950.md)令跨步累加器 `l0cDv0/l0cDv1` 保持 `unitFlag=0U` + 显式 `HardEvent::M_FIX`）重测 `R26ab` `RCMS` 在 `PIPE_V` 清除后的真实收益：

| `2×2` 矩阵单元（`1650 MHz`） | H16 `msopprof` (`us`) | H16 `fix / vec / mte2 / mte3` (`us`) | H16 `msprof` (`us`) | H32 `msprof` (`us`) | GQA `msprof` (`us`) | **WAN 非因果 `msprof` (`us`)** |
|---|---:|---|---:|---:|---:|---:|
| `arm_00_r38a` (`0 / 0`) | `17,077.7` | `16238 / 14346 / 5365 / 9183` | `17,440.1` | `36,460.0` | `17,573.7` | `10,460.5` |
| `arm_01_rcms_only` (`0 / 1`) | `17,341.6` (`+263.9`) | `16551 / 14524 / 5656 / 8711` | `17,652.7` (`+212.7`) | `36,688.1` (`+228.1`) | `17,741.8` (`+168.1`) | `10,590.8` (`+130.3`) |
| **`arm_10_tb_only` (`1 / 0`)** | **`16,988.8` (`-88.9`)** | **`16133 / 13553 / 5531 / 9368`** | **`17,209.5` (`-230.6`)** | **`35,801.3` (`-658.7`)** | **`17,386.1` (`-187.6`)** | `10,347.5` (`-113.0`) |
| `arm_11_joint_tb` (`1 / 1`) | `17,026.0` (`+37.2` vs `10`) | `16226 / 13547 / 5636 / 8673` | `17,256.4` (`+46.9`) | `36,171.9` (`+370.6`) | `17,463.5` (`+77.4`) | **`10,313.4` (`-34.2` vs `10`)** |

**相变机理与选型法则**：
1. **超可加交互真实存在，但存在因果/非因果分叉**：在 H16 `msopprof` 上，`(arm_11 - arm_00) = -51.7 us` 相比线性叠加预期 `(-88.9) + (+263.9) = +175.0 us` 展现 **`-226.7 us` 强超可加协同**，且 `RCMS` 在 Track B 下将 `aiv_mte3` 大砍 **`-695.5 us`**（`9,368.3 -> 8,672.7 us`），再次证实共享 `L1` 端口冲突缓解机制。
2. **为何因果路径仍须剪枝 `RCMS=1`（固定 `RCMS=0`）**：在 `unitFlag=3U` 与跨 `K2` 持久流水已经压平大部分 AIC 气泡后，`RCMS` 的 `dV0/dV1` 拆分与 `qtL1/Next2` 重排在因果三角短行负载下抬高了 **`aic_fixpipe +92.7 us`**（`16,133.4 -> 16,226.1 us`）、**`aic_mte2 +105.1 us`**（`5,531.1 -> 5,636.2 us`）与 **`aic_scalar +479.7 us`**（`3,223.5 -> 3,703.2 us`），导致全部因果形状净亏 **`+46.9 us`（H16）/ `+370.6 us`（H32）/ `+77.4 us`（GQA）**。
3. **为何非因果 `WAN` 翻正净胜**：在均匀满块的非因果 `wan_32760_h5_unmasked` 上无因果短行不均衡，`RCMS=1` 将 `aiv_mte3_ratio` 从 `0.5545` 压至 `0.509`、`aic_mte2_ratio` 从 `0.302` 压至 `0.293`，反超 `arm_10_tb_only` **`-34.2 us`** 达 **`10,313.4 us`**（相对 `arm_00` `-147.2 us`，`2×2` 协同 `-164.5 us`）。因此部署策略应为：**因果一律 `RCMS=0`（`arm_10_tb_only`），仅非因果全注意力且 `Track B=1` 时按需评估 `RCMS=1`**。

## 验证信号

- **R38a 精度、NaN 与静态校验**：`14/14`（`10` 精度形状 + `4` `P256 > 464.0f` NaN 压力场景）全部 PASS，`0` 非有限，`dK/dV` `9/10` 保持 `0-ULP`（全量 `<=1-ULP`），`dQ` `<=1-ULP`、`gt2=0`；`solve-bb-dag` 证实 4 臂 `vf_r232 = 0 B`、`total_true_spills = 0`、`total_vf_words = 10,046`、`VF #2` `mii_rec 14 -> 1` 且 `peak_v = 11` 无增压；`b3_full` 刷新 `H16 msopprof 17,070.9 us` / `msprof 17,437.3 us` / `WAN 10,451.0 us` / `GQA 17,556.6 us`（来源平台：Ascend 950；证据等级：artifact_verified）。
- **R38b 精度、向后兼容与 `2×2` 实测**：`14/14` 形状/NaN 场景 × `4` 矩阵单元 = `56/56` 全部 PASS、`0` 挂死、`0` 非有限；`metadata[3]==0`（`arm_00` / `arm_01`）保持 `0-ULP` 向后兼容；`arm_10_tb_only`（`metadata[3]==1`）全 10 形状 BF16 cosine `0.997234–0.998647` 且首次将 H16 `msopprof` 压入 17 ms 内至 **`16,988.8 us`**（`-405.3 us / -2.33%` vs `r37a_base`，`aiv_vec -792.7 us`），`solve-bb-dag` 证实 `vf_r232 = 0 B`、`total_vf_words = 10,738`、`icache_cliff_safe = true`（来源平台：Ascend 950；证据等级：artifact_verified）。

## 失效边界

1. **已测与未测范围**：全部结论仅在 **Ascend 950DT（`32` AIC / `64` AIV，`1650 MHz`）、CANN `9.2`、MXFP8 `FlashAttentionGrad` `S2`（`D = 128`）** 上实测验证；未在 BF16/FP16、`D != 128`、24/28-AIC SKU 或 CANN 9.3+ 上复测。
2. **Track B 与基线非逐位一致的精度语义**：`Q_tilde = Q * scale` 在 MXFP8 量化前把 `scale` 折入 `Q`，导致 `arm_10` 相对 `arm_00` 存在约 `500 BF16 ULP` 的正常量化路径差异（但对 FP64/BF16 参考的余弦与 `rel_l2` 持平或更优）；需要 `0-ULP` 回归对拍时须保持 `metadata[3] == 0`，且启用 `metadata[3] == 1` 时必须在 E2E 账本中诚实计入未摊销的 `aclnnMuls` 预缩耗时（短序列小计算量下若核内增益小于 `aclnnMuls` 则不应开启）。
3. **`DS_TILE_ROW_BYTES = 8,448 B` 跨路径耦合红线**：任何共享 `S2RunSingleTileVfR8` 的内核路径（如 `S1`）必须与 `S2` 保持 `8,448 B` 块步长和 `S2CopyDsSlabToL1Sq/Kv` 双半块搬运严格一致，且 `UB = 253,952 / 253,952 B` 已零余量，不可再向 `dsSlabAll` 追加字节。
4. **`R26ab` `RCMS` 因果禁区与 `unitFlag=0U` 红线**：在已开启 `unitFlag=3U` + 跨 `K2` 持久流水的 `S2` 核上，严禁对因果工作负载默认打开 `QFAG_S2_RCMS_L1_ALIAS=1`（必亏 `+47..+371 us`）；且即使在非因果场景评估 `RCMS=1`，`l0cDv0/l0cDv1` 也必须锁定 `unitFlag=0U` + 显式 `HardEvent::M_FIX`。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`VF #2 PlainScaleBits 11-VALU int32_t Adds DeInterleave uint8_t 8-DataBlock VSSTB 33U mii_rec 14 to 1`、`DS_TILE_ROW_BYTES 8448B S2CopyDsSlabToL1Sq S1 shared UB slab sync`、`QFAG_S2_CROSS_K2_GQA_GATE b1_gqagate +33.8 us GQA negative finding`、`Track B Q_tilde Q*scale metadata[3]==1 Phase 2 AIV dQ scale aiv_vec -793 us sub-17ms 16988.8 us`、`R26ab RCMS 2x2 synergy -226.7 us unmasked WAN -34.2 us vs causal H16 H32 +47 +371 us boundary`、`aic_fixpipe 16133 us 95.0% physical wall after PIPE_V cleared below PIPE_FIX`

## 相关知识

- [Ascend 950 MXFP8 FAG S2 unitFlag=3U Fixpipe PMU 假饱和、VF 展开 VReg 争抢与跨 K2 持久流水](s2_unitflag3_fixpipe_pmu_vf_unroll_vreg_and_cross_k2_persist_950.md)：本卡基于的 `R37a/R37b` 基线，给出 `unitFlag=3U` PMU 假饱和判据、`l0cDv0/l0cDv1` `unitFlag=0U` 安全契约与 `VF` 展开 `20->22` VReg 争抢负对照；本卡用零 VReg 增压的 `VF #2` `(r, r+32)` `VSSTB(33U)` 与 Track B `Q_tilde` 进一步突破 17 ms。
- [Ascend 950 模调度与 PIPE_V 超可加协同及 Q 驻留原子拐点](rcms_modulo_schedule_pipev_synergy_and_q_stationary_crossover_950.md)：提供 `R26ab` `RCMS` 原语与 `Mins(448.0f)` 硬红线；本卡补充其在 `unitFlag=3U` + 跨 `K2` 持久流水 + Track B 之后的 `2×2` 因果（负收益）与非因果（翻正）相变边界。
- 内置知识库参考（`[built-in]`）：`ops/ascendc/runbooks/compilation/arch35_arange_adds_uint32_banned`（解释为何 `PlainScaleBits` 中 `Adds` / `Mins` 须借 `int32_t` 视图避开 `arch35` `uint32_t` 编译白名单报错）。
