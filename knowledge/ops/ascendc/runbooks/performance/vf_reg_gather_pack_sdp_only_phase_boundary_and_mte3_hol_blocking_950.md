---
type: Runbook
title: "Ascend 950 VF 寄存器 Gather 广播、S/dP 早释相变拐点与 MTE3 队头阻塞定律"
description: "基于 Ascend 950（dav-c310 / arch35）32 核 msopprof 与对称 ABBA 实测，给出 MXFP8 FlashAttentionGrad 三项定律：用 __simd_vf__ 寄存器级 Reg::Gather 替代块尺度 StoreAlign 加 LocalMemBar 与 LoadAlign，消除尺度暂存 UB 往返与 SMEM_BAR 停顿（ldu_cflt 下降、dK/dV 0-ULP）；恢复强制 Mins 饱和后须关闭 dV0/dV1 模拆分；AIV PIPE_MTE3 跨核原子队头阻塞定律：跨核全局 FP32 原子归约严禁借道共享 UB -> L1 供数的 AIV PIPE_MTE3，必须留在独立 AIC PIPE_FIX<GM> 通道。"
tags:
  - task.optimization
  - topic.performance.analysis
  - topic.implementation.pipeline
  - topic.implementation.atomic
  - topic.programming_model.execution_model.simd
  - topic.memory
status: draft
sources: []
created_at: "2026-11-27T14:55:00Z"
updated_at: "2026-12-10T03:51:00Z"
platforms:
  - "950"
---

# Ascend 950 VF 寄存器 Gather 广播、S/dP 早释相变拐点与 MTE3 队头阻塞定律

> **适用平台与版本**：Ascend 950（`dav-c310` / `arch35`，`32` AIC + `64` AIV 子核独占，`1650 MHz`）、CANN 9.2；实测覆盖 MXFP8 `FlashAttentionGrad`（`D = 128`，`1×16×32768×128` 因果 MHA、`1×5×32760×128` 非因果全注意力及 `4K` MHA/GQA）。
> ⚙️ **命名口径**：架构代号 `dav-c310` / `arch35`；源内宏 `__NPU_ARCH__ == 3510`（常写作 `dav-3510`）与编译器实参 `--cce-aicore-arch=dav-c310` 是**同一芯片的两套命名，不可互换**（见 [编译器 flag 在错语言模式下被静默忽略](../compilation/compiler_flag_wrong_language_mode_silently_ignored.md)：`--cce-aicore-arch=dav-3510` 在真实 device 模式下报 `Unsupported CCE architecture`）。
>
> **来源说明（2026-11-27）**：`dav_c310` 指令级审计、4 场景 `P256 > 464.0f` 对抗有限性门禁、`80-Hot` 纯核 / `40-Hot` `SBH` 对称 `ABBA` 与 32 核 `msopprof`（`PipeUtilization`、`L2Cache`、`Memory`、`ResourceConflictRatio`）均来自物理卡独占实测；按治理规范以 `draft` 收录。

## 适用场景

1. **`__simd_vf__` 块量化/归约微核消除内部 `LocalMemBar<VEC_STORE, VEC_LOAD>()`**：当微核把少量通道（如 `4~8` 个块尺度/倒数）`StoreAlign` 到 UB 再用 `LoadAlign<DIST_BRC_B32>` 广播回寄存器，希望在不破坏跨 VF `PipeBarrier<PIPE_V>()` 安全契约的前提下彻底清零 UB 暂存往返与 `SMEM_BAR` 排空停顿。
2. **数值保护恢复后（如补回 `4× Mins(x, 448.0f)`）出现模调度回退（`+0.07 ~ +0.21 ms`）的诊断与选型**：当矢量微核因必要数值钳位重新成为 `#1` 主瓶颈（`aiv_vec > aic_fixpipe`）时，精确裁剪哪些跨核/模调度原语应当保留、哪些应当关闭，并设计同时覆盖因果尖峰与非因果平坦分布的越界正对照门禁。
3. **评估“仅卸载 `1` 块互质错位梯度到空闲 `AIV PIPE_MTE3`”的混合分流上限**：当 `aic_fixpipe` 略高于 `aic_cube`（`+720 ~ +1,125 us`）而 `aiv_mte3` 占比仅 `50%~54%` 时，判断半卸载（`1` 块走 `UB -> MTE3`、`1` 块留 `AIC Fixpipe<GM>`）能否绕开四路原子瓶颈。

## 一、`__simd_vf__` 寄存器级 `AscendC::Reg::Gather` 零暂存广播（`VF2_REGPACK`）

在 `[64, 128]` 双轴 `[32, 32]` `MXFP8` 块量化微核 `VF #2` 中，前序 `VF2_MASK32` 虽将 UB 暂存窄写压至 `2 × 32 B`，但仍需经历 `StoreAlign -> LocalMemBar<VEC_STORE, VEC_LOAD>() -> 16× LoadAlign<DIST_BRC_B32>` 的完整局部内存排空链。利用 `dav-c310` SIMT 寄存器混洗指令 `AscendC::Reg::Gather(dst, src, laneIdx)` 可将其**100% 留在寄存器文件内完成**：

- **关键硬件语义（`0` 基元素通道索引而非字节偏移）**：`AscendC::Reg::Gather` 的第 3 参数为 **`0..63` 的元素通道号（lane index）**，而非字节偏移（传 `0, 4, 8, 12` 会误读第 `4, 8, 12` 通道导致尺度错位！）。
- **跨 VF 同步红线**：仅消除 **同一 `VF #2` 内部** 的 `scale/inv` 暂存 `LocalMemBar`；`VF #1`（`StoreAlign` 写 `dsUb`）与 `VF #2`（`LoadAlign` 读 `dsUb`）之间的宿主侧 `AscendC::PipeBarrier<PIPE_V>()` **必须原样保留**。

```cpp
// VF #2 零 UB 暂存、零 LocalMemBar 寄存器广播与双块 E8M0 打包范式（VF2_REGPACK）
// 注意：Gather 索引为 0-based 元素通道号（0, 1, 2, 3），严禁传入字节偏移！
uint32_t invIdx0 = 0U, invIdx1 = 1U, invIdx2 = 2U, invIdx3 = 3U;
AscendC::Reg::Gather(inv0, invU, invIdx0); // 全宽广播子块 0 倒数尺度
AscendC::Reg::Gather(inv1, invU, invIdx1); // 全宽广播子块 1 倒数尺度
AscendC::Reg::Gather(inv2, invU, invIdx2); // 全宽广播子块 2 倒数尺度
AscendC::Reg::Gather(inv3, invU, invIdx3); // 全宽广播子块 3 倒数尺度

// 仅前 8 通道打包 [2, 2] uint8_t E8M0 尺度头，0 次 UB 读、0 次 LocalMemBar：
uint32_t pairBase = ((tid >> 2U) & 1U) ? 2U : 0U;
uint32_t loLane = pairBase + ((tid >> 1U) & 1U); // 偶对取 {0, 1}，奇对取 {2, 3}
uint32_t hiLane = pairBase + 1U;
AscendC::Reg::Gather(encLo, encU, loLane);
AscendC::Reg::Gather(encHi, encU, hiLane);
```

- **硅上指令与 32 核 `msopprof` 净收益（对比 `VF2_MASK32` `r27_kv_vf_mins448`，控制其余条件完全一致）**：
  - `SIMD_VF` 实指令字 **`8,291 -> 8,258`（`-33` 字）**，`AIV` 文本 **`36,102 -> 35,939`（`-163` 字）**，`VLD_VST` **`1,362 -> 1,345`（`-17` 条）**，`vf_r232 = 0 B`。
  - UB 读端口银行冲突率 `aiv_vec_ldu_cflt_ratio` 由 **`0.009` 降至 `0.007`（`-22%`）**；`32K` 因果 `aiv_vec` 下降 **`-80.54 us`**（`14,514.1 -> 14,433.6 us`）、`aiv_scalar` 下降 **`-232.71 us`**；`32760` 非因果 `aiv_vec` 下降 **`-32.22 us`**、`aiv_scalar` 下降 **`-149.72 us`**；全部 4 组几何形状纯核 `80-Hot ABBA` 全面胜出，且 `dK / dV` **`100%` `0-ULP` 逐位一致**。

## 二、`Mins(448.0f)` 恢复后的管线相变拐点与非因果平坦分布门禁设计

### 1. 为何补回 `4× Mins(x, 448.0f)` 后必须关闭 `dV0/dV1` 模拆分、仅保留 `Mode-4 {14, 11}` 早释？

补回 `VF #1` 强制 `4× Mins(x0..x3, 448.0f)`（`VMIN_VMAX` 由 `866` 增至 `898`）后，`32K` 因果与 `32760` 非因果的 `aiv_vec` 分别回升至 **`14,482.2 us` 与 `8,938.6 us`**，重新高出 `aic_fixpipe`（`13,882.3 / 8,676.8 us`）达 **`+600 us` 与 `+262 us`**。此时管线屋顶发生定性相变：
- 若继续开启 `dV0/dV1` 奇偶半轮模拆分与 `qtL1` 解耦（`R26=7`），由于 `AIV PIPE_V` 重回绝对主屋顶，提前完成的 AIC 在跨核同步处反向空等并拉长 `aic_mte2`（`+234.7 ~ +276.1 us`），使 `r26c_mins448` 较主线基线回退 **`+146.8 us`（Qwen PMU）/ `+48.6 us`（WAN PMU）**（对应 `SBH ABBA` `+0.128 / +0.080 ms`）。
- **最优裁剪法则（`R26=1`：仅保留 `Mode-4 {14, 11}` `(S, dP)` 非对称早释 + 无损 `VF` 压缩）**：关闭 `dV` 模拆分、仅保留零副作用的 `S` 半槽早释与 `VF2_REGPACK` / `VF2_MASK32` 后，`aic_mte2` 立即回落 `-283.1 us`（Qwen）/ `-476.6 us`（WAN），全面击败 `r26c_mins448` **并净胜主线基线 `b8de07bc3`**：

| 分支（`1650 MHz`，全部强制含 `4× Mins(x, 448.0f)`） | Qwen `32K` `aic_t (us)` | WAN `32760` `aic_t (us)` | Qwen `32K` `SBH (ms)` | WAN `32760` 纯核 (`ms`) | WAN `32760` `SBH (ms)` |
|---|---:|---:|---:|---:|---:|
| **主线基线（`b8de07bc3`，`R26=0`）** | `17,341.01` | `10,675.31` | `18.7433` | `10.9951` | `11.1930` |
| **`dV` 模拆分组（`r26c_mins448`，`R26=7`）** | `17,487.81` (`+146.8`) | `10,723.94` (`+48.6`) | `18.8708` (`+0.128`) | `11.0716` (`+0.077`) | `11.2727` (`+0.080`) |
| **仅 `S/dP` 早释伴随组（`r27_sdp_vf_mins448`，`R26=1`）** | — | — | `18.7642` (`-0.107` vs `r26c_mins448`) | **`10.9435` (`-0.052 -/-`)** | `11.2007` (`-0.072` vs `r26c_mins448`) |
| **仅 `S/dP` 早释 + `Gather`（`r28s_sdp_swizzle_regpack`，`R26=1`）** | **`17,310.76` (`-30.3`)** | **`10,652.12` (`-23.2`)** | **`18.7566` (`-0.114` vs `r26c_mins448`)** | **`10.9858` (`-0.009`)** | **`11.1700` (`-0.023 -/-`)** |

> **表内差值的基线约定**：未标注与标 `-/-` 的格子均为**对主线 `b8de07bc3`**；标 `vs r26c_mins448` 的格子是**对同表 `dV` 模拆分组**（`R26=7`），不是对主线。这三格换算成对主线分别是：`r27_sdp_vf_mins448` Qwen SBH **`+20.9 us`**、WAN SBH **`+7.7 us`**；`r28s_sdp_swizzle_regpack` Qwen SBH **`+13.3 us`**——即在 SBH 口径上这两组相对主线并未更快。因此「Qwen `32K` 反超主线」只在 `aic_t`（纯核）列成立，不可外推到 SBH 口径。

### 2. 为何非因果 `32K` 随机输入对 `LSE - 0.85` 呈假阴性？（正对照门禁校准公式）

- **因果注意力的首行尖峰**：因果掩码第 `0` 行仅关注 `1` 个 token（`P_{0,0} = 1.0 => P256 = 256.0`），因此仅需 `LSE' = LSE - 0.85`（`256 * e^{0.85} = 598.9 > 464.0f`）即可在省 `Mins` 分支上稳定打出 **`2,816` 个 `dV NaN`**。
- **非因果全注意力的均匀稀释效应**：在 `S_{kv} = 32,760` 的非因果标准正态输入上，`LSE ≈ ln(S_{kv}) + 0.5 ≈ 10.9`，单元素最大概率仅 `max(P) ≈ 1.2e-3`（`max(P256) ≈ 0.31 << 464.0f`），因此 `LSE - 0.85` 仅将 `P256` 抬至 `0.73`，**无法触发未钳位溢出**（解释了为何非因果随机用例常漏检该缺陷，直至真实模型出现 Attention Sink 尖峰才暴雷）。**门禁准则**：非因果形状正对照必须满足**主式** `delta_LSE >= ln(600 / max_P256)`；按本行实测 `max_P256 ≈ 0.31` 该门槛为 **`≈ 7.57`**。⚠️ `ln(2.4 * S_{kv})` 只是**均匀分布近似**（均匀时 `max_P256 ≈ 256 / S_{kv}`，`600 / (256 / S_{kv}) ≈ 2.34 * S_{kv}`），在 `S_{kv} = 32,760` 下为 `≈ 11.27`，与按实测峰值算出的 `7.57` 相差约 `3.7`（均匀假设的 `0.0078` 与实测 `0.31` 差约 `40×`），**二者不等价、不可写成 `≈`**。实际采用 `LSE - 9.0`（`32K`）是高于实测门槛 `7.57` 的**经验裕量**，本卡无进一步来源依据，实测在省 `Mins` 分支打出 **`20,584,832` 个 `dV NaN`**，而全部含 `Mins(448.0f)` 分支保持 `(0, 0, 0)` 非有限值与 `0-ULP` `dK/dV`）。

## 三、`AIV PIPE_MTE3` 跨核原子队头阻塞定律（`1-dQ` 互质混合分流证伪）

为验证 `KV-Stationary` 下能否仅将下半轮 **`1` 块 `dQ1`** 经 `AIC Fixpipe<UB>(ubGradBuf)` 卸载至空闲 `AIV PIPE_MTE3`（配合 `0x21600 B` 互质错位消除 L2 切片锁步），对比单因子对照 `r28a_swizzle_regpack`（`2` 块 `dQ` 均走 `AIC Fixpipe<GM>`）与 `r28c_hybrid_1dq_synergy`（`dQ0` 留 `AIC Fixpipe<GM>`，`dQ1` 走 `UB -> AIV PIPE_MTE3`）：

| 指标（32 核 `msopprof` 均值） | Qwen `32K` 全留 `AIC` (`r28a`) | Qwen `32K` `1-dQ` 混合 (`r28c`) | WAN `32760` 全留 `AIC` (`r28a`) | WAN `32760` `1-dQ` 混合 (`r28c`) |
|---|---:|---:|---:|---:|
| **`aic_fixpipe_time (us)`** | `13,870.50` | **`12,512.84` (`-1,357.7`，已 `< Cube`!)** | `8,671.84` | **`7,785.25` (`-886.6`，已 `< Cube`!)** |
| **`aiv_mte3_time (us)`** | `8,665.03` | **`10,615.05` (`+1,950.0`)** | `5,245.86` | **`6,553.32` (`+1,307.5`)** |
| **`aiv_write L2` 命中率** | `97.41%` | **`97.64%`**（排除 L2 失配） | `98.63%` | **`98.62%`**（排除 L2 失配） |
| **`aiv_vec_wait_ratio`** | `0.975` | **`0.787`（供数断流特征）** | `0.980` | **`0.791`（供数断流特征）** |
| **总核耗时 `aic_time (us)`** | **`17,476.60`** | `17,937.54` (**`+460.94` 劣化**) | **`10,693.05`** | `10,936.46` (**`+243.42` 劣化**) |

- **根本硬件机理（单队列顺序 DMA 队头阻塞 + 单槽 `ubGradBuf` 耦合）**：尽管 `aic_fixpipe` 如期压至 `aic_cube` 以下且 `aiv_mte3` 总活跃时长（`10.62 / 6.55 ms`）仍低于 `aiv_vec`（`14.44 / 8.92 ms`），但每个 AIV 子核仅有一条**严格按序执行的 `PIPE_MTE3` 队列**。在下半轮插入 `32 KiB`（`8,192` float）跨核 `SetAtomicAdd<float>` 写回时，64 个 AIV 子核在 L2 原子 RMW 端口上的突发排队（单块增耗时 `~760~950 cyc`）**直接队头阻塞（Head-of-Line Blocking）紧随其后的 `CopyUbufToCbuf(dsKvL1)`（`UB -> L1` 跨核供数）**，推迟 AIC `MM_DK0` 的 `L1 -> L0` 发射（`aic_mte1_wait_ratio` 升至 `0.927 / 0.937`）并占用单槽 `ubGradBuf` 阻塞 `Fixpipe(dK0)`。**普适结论**：在 `dav-c310` CV 紧耦合算子中，无论 `1/2/3/4` 块、无论是否互质错位，**跨核全局 `FP32` 原子归约严禁借道共享 `UB -> L1` 供数职责的 `AIV PIPE_MTE3`**，必须留在独立 `AIC PIPE_FIX<GM>` 通道！

## 验证信号

- 物理卡独占实测确认：`r28_mode0_chk` 与 `b8de07bc3` 编译产物逐字节一致（`SHA-256 = a7d6e7e8c1fd...`）；4 场景 `P256 > 464.0f` 门禁 40/40 断言通过；`r28s_sdp_swizzle_regpack` 在 32 核 `msopprof` 上较 `b8de07bc3` 快 **`-30.25 us`（Qwen 32K）/ `-23.19 us`（WAN 32760）**、较 `r26c_mins448` 快 **`-177.05 us` / `-71.82 us`**，在 `WAN 32760 SBH` 与 `Qwen 4K` 上对称 `ABBA` 双腿全胜（`-/-`），伴随分支 `r27_sdp_vf_mins448` 在 `WAN 32760` 纯核对称 `ABBA` 双腿全胜 **`-0.0516 ms`（`-/-`）**（来源平台：Ascend 950；证据等级：artifact_verified）。

## 失效边界

1. **`AscendC::Reg::Gather` 索引单位红线**：`Gather(dst, src, idx)` 的 `idx` 必须传元素下标 `0..N-1`（如 `float/uint32` 的第 `0, 1, 2, 3` 通道传 `0, 1, 2, 3`），传字节偏移（`0, 4, 8, 12`）会产生静默数值错误；且跨 `__simd_vf__` 共享同一 UB 缓冲区时仍须保留宿主 `PipeBarrier<PIPE_V>()`。
2. **`dV` 奇偶模拆分的重开条件**：仅当后续无损优化（如消除 `VF #1` 内部 `10` 条寄存器溢出）重新将含 `Mins(448.0f)` 的 `aiv_vec` 压至 `<= aic_fixpipe` 时，才可重新联调 `dV0/dV1` 模拆分；在 `aiv_vec > aic_fixpipe` 区间内必须保持仅开 `Mode-4 {14, 11}` 早释（`R26=1`）。
3. **`1:1` MHA 与 GQA 的 `0x21600 B` 错位步距权衡**：在 `tG == 1`（无多查询头共享同一 KV 头）形状上，`0x21600 B` 互质步距使 Phase 0 清零与 Phase 2 归约跨度略增 `4.3%`（纯核约 `+12 ~ +42 us`），工程集成建议将 `0x21600 B` `dQ` 错位门控于 `tG > 1U`。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`AscendC Reg Gather 0-based lane index LocalMemBar VEC_STORE VEC_LOAD DIST_BRC_B32`、`VF2_REGPACK register scale broadcast zero UB scratch`、`Mins 448 PIPE_V shadow regime dV modulo split vs Mode-4 14 11 S dP early release`、`PIPE_MTE3 head-of-line blocking CopyUbufToCbuf 1-tile hybrid dQ SetAtomicAdd`、`diffuse vs peaked LSE perturbation P256 464 E4M3FN NaN witness gate`

## 相关知识

- [Ascend 950 GQA 门控零除法错位、S/dP 早释胜单 VF 融合与死代码事件号错位排障](gqa_gated_zero_div_swizzle_sdp_vs_vf_fusion_and_bisheng_dead_setcrosscore_950.md)：落地本卡 `tG > 1U` 零除法互质错位统一 MHA/GQA 最优核，并量化双 `VF` 早释胜过单 `VF` 全融合 `31~65 us` 及 `bisheng` 死代码 `SetCrossCore` 死锁根因。
- [Ascend 950 Q 驻留四路原子瓶颈、VF 掩码压缩与 E4M3 饱和陷阱](q_stationary_l2_workspace_overflow_mte3_atomic_and_vf_mask32_950.md)：前序 `VF2_MASK32`（被本卡 `VF2_REGPACK` 进一步推进 `-80.5 us` `aiv_vec`）及 `Q-Stationary` 四路原子证伪。
- [Ascend 950 模调度与 PIPE_V 超可加协同及 Q 驻留原子拐点](rcms_modulo_schedule_pipev_synergy_and_q_stationary_crossover_950.md)：提供 `Mode-4 {14, 11}` 早释与 `dV` 模拆分原语，本卡给出补回 `Mins(448.0f)` 后的 `R26=1 vs R26=7` 相变裁剪准则。
- [Ascend 950 Fixpipe 原子上限、互质错位与 VF 缓存悬崖](fixpipe_vs_mte3_atomic_ceiling_coprime_l2_swizzle_and_vf_icache_cliff_950.md)：双路 `dQ` 卸载瓶颈基线，与本卡单路互质 `1-dQ` 队头阻塞证伪共同封闭 `UB -> PIPE_MTE3` 跨核原子路径。
- 内置知识库参考（`[built-in]`）：`ops/ascendc/runbooks/precision/ub_dependent_vf_calls_keep_pipebarrier`（跨 `VF` 共享 `UB` 必须保留宿主 `PipeBarrier<PIPE_V>()`）。
