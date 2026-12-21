---
type: Runbook
title: "Ascend 950 Q 驻留四路原子瓶颈、VF 掩码压缩与 E4M3 饱和陷阱"
description: "基于 Ascend 950（dav-c310 / arch35）32 核 msopprof 与对称 ABBA 实测，给出 MXFP8 FlashAttentionGrad 三项准则：256 KiB L0C 下 Q-Stationary 虽压低 aic_fixpipe，但每步四块全局 SetAtomicAdd 叠加单槽 ubGradBuf 串行化使 PIPE_MTE3 暴涨而整体慢于 KV-Stationary；VF #2 求逆加 maskU8 StoreAlign 消除 448B UB 冗余写。"
tags:
  - task.optimization
  - topic.performance.analysis
  - topic.implementation.atomic
  - topic.implementation.pipeline
  - topic.memory
  - topic.programming_model.execution_model.simd
status: draft
sources: []
created_at: "2026-11-27T11:40:00Z"
updated_at: "2026-12-10T03:51:00Z"
platforms:
  - "950"
---

# Ascend 950 Q 驻留四路原子瓶颈、VF 掩码压缩与 E4M3 饱和陷阱

> **适用平台与版本**：Ascend 950（`dav-c310` / `arch35`，`32` AIC + `64` AIV 子核独占，`1650 MHz`）、CANN 9.2；实测覆盖 MXFP8 `FlashAttentionGrad`（`D = 128`，`Qwen 1×16×32768×128` 因果、`WAN 1×5×32760×128` 非因果及 `4K` MHA/GQA）。
>
> **来源说明（2026-11-27）**：32 核 `msopprof`（含 `PipeUtilization`、`L2Cache`、`Memory`）、`80-Hot` 纯核 / `40-Hot` `SBH` 整反向对称 `ABBA`、`dav_c310` 反汇编及单点见证精度对照均来自物理卡闭环实测；因原始业务工程未公开，本卡按治理规范以 `draft` 收录。

## 适用场景

1. **`256 KiB L0C` 矩阵核上的反向算子驻留轴（`KV-Stationary` vs `Q-Stationary`）架构决策**：当小头数非因果形状工作集完全装入 `128 MB` L2 时，判断切换 `Q-Stationary` 消除 `dQ` `Fixpipe` 原子写能否获得端到端净收益。
2. **`__simd_vf__` 双轴量化微核减指令与函数内联边界调优**：在不损失 1 bit 数值精度且死守 `SIMD_VF < 15,400` 字悬崖的前提下压缩 `[32, 32]` `E8M0` 块尺度打包与求逆开销，并权衡跨路径共享 `noinline __simd_vf__` 的调用成本。
3. **`fp8_e4m3fn_t` 窄化转换防 `NaN` 溢出与 `__mix__(1, 2)` 跨核同步除错**：排查偶发仅出现在 `dV`（而 `dQ/dK` 正常）的大面积 `NaN`、累加器被清零或循环末步跨核信用抢占错误。

## 一、为何 `256 KiB L0C` 下 `KV-Stationary` 严格优于 `Q-Stationary`？

在 `WAN 1×5×32760×128` 非因果全注意力（`640` 个外层 `256` 行块 = 恰好 `20.0` 整波次铺满 `32` 核，全部 `KV` 仅 `21.6 MB << 128 MB` L2）上，实测对比 `KV-Stationary` 与两种 `Q-Stationary` 分流方案（`4-UB/0-GM` 全走 `UB -> PIPE_MTE3` 原子加，以及 `3-UB/1-GM` 让 `dV0` 走 `AIC Fixpipe<GM>` 原子加）：

| 方案（`WAN 1×5×32760×128` 非因果，`1650 MHz`） | `80-Hot` 纯核 (`ms`) | `SBH` 整反向 (`ms`) | `aic_fixpipe (us)` | `aic_mte2 (us)` | `aiv_vec (us)` | `aiv_mte3 (us)` | `aic_rd / aiv_wr L2` 命中率 |
|---|---:|---:|---:|---:|---:|---:|---:|
| **`HiF8` `Q-Stationary`（参考）** | `10.0026` | `10.4067` (`4Q`) | `7,063.7` | `2,698.4` | `6,380.2` | `5,529.5` | — |
| **`MXFP8 KV-Stationary`（`r27_kv_vf`）** | **`11.0988`** | **`11.3348`** | `8,377.5` | `3,195.1` | `8,352.1` | **`5,304.8`** | `83.97% / 98.11%` |
| **`MXFP8 Q-Stat 3-UB / 1-GM`（`r27b_qstat_ub3`）** | `11.9496` (`+0.851`) | `12.1957` (`+0.861`) | `7,649.8` | **`2,989.9`** | `8,292.3` | **`7,076.4`** (`+1,771.6`) | **`97.96% / 98.24%`** |
| **`MXFP8 Q-Stat 4-UB / 0-GM`（`r27a_qstat_ub4`）** | `12.2779` (`+1.179`) | `12.6061` (`+1.271`) | **`6,756.9`** (`-1,620.6`) | **`2,992.9`** | `8,288.1` | **`8,175.3`** (`+2,870.5`) | **`97.96% / 98.25%`** |

**第一性原理根因（全分流比 `UB_GRADS = 0..4` 数学排除）**：
1. **排除了 `L2` 容量失配假说**：`msopprof` `L2Cache.csv` 实测 `Q-Stationary` 的 `aic_rd` 与 `aiv_wr` L2 命中率高达 **`97.96%` 与 `98.25%`**，`aic_fixpipe` 也精准兑现了 **`-1,620.6 us`** 降幅（`8,377.5 -> 6,756.9 us`），证明局部微流水设计完全命中预期。
2. **真正的死结是 `256 KiB L0C` 引发的“全局原子写块数 `4 vs 2` 不对称”**：`[128, 128]` `FP32` 分块每块占 `64 KiB` `L0C`；`256 KiB` `L0C` 扣除 `2` 块动态 `S / dP` 乒乓槽（`128 KiB`）后，仅剩 **`2` 块（`128 KiB`）常驻累加槽**：
   - **`KV-Stationary`**：`dV0, dV1` 常驻 `L0C`（内层 `0` 次写回）；`dK0, dK1` 累加至每核独占的 `16 MB` 私有 L2 暂存区（普通覆盖写/核内私有累加，**`0` 次跨核全局原子竞争**）；全算子每步仅需向外写 **`2` 块跨核全局 `FP32 SetAtomicAdd`（`dQ0, dQ1`，工作区 `80.0 MiB`）**。
   - **`Q-Stationary`**：`dQ0, dQ1` 常驻 `L0C` 后，剩余 **`4` 块梯度（`dK0, dK1, dV0, dV1`）全部变成跨 `Q2` 任务的全局 `FP32 SetAtomicAdd`（工作区翻倍至 `160.0 MiB`，即 `2 × 83,886,080 B = 167,772,160 B`）**！由 `4-UB` 与 `3-UB` 差分实测可知，每向 AIV `PIPE_MTE3` 卸载 `1` 块全局原子写，`aiv_mte3` 刚性增加 **`+1,098.8 us`（`0.429 us/步 = 708.2 cyc/块`）**，且受限于 `253.4 / 256 KiB` UB 预算下仅能分配单槽 `32 KiB` `ubGradBuf`（`BuffersPolicySingleBuffer`），`AIC Fixpipe(L0C->UB)` 与 `AIV DataCopy(UB->GM)` 在单槽上逐块串行等待（附加 `+1.04 ~ +1.74 ms` 耦合气泡）；若把 `2` 块改回 `AIC Fixpipe<GM>`（`2-UB/2-GM`），`aic_fixpipe` 升至 `6,756.9 + 2×892.9 = 8,542.7 us > 8,377.5 us`，叠加翻倍的 Phase 0 清零与 Phase 2 `FP32->BF16` 归约（`~640 us` vs `~320 us`），**`0..4` 全部五种分流比均严格慢于 `KV-Stationary`**。
     - **上一条的口径说明**：其中「步」是**每个 AIV 平均分摊的逻辑 tile 对数** `2,560`（`WAN 32760`：`5 heads × 256 Q-tiles × 128 KV-tiles ÷ 64 AIV`），分子 `aiv_mte3` 为 **64 个 AIV 上的聚合值**，故 `1,098.8 ÷ 2,560 = 0.4292 us/步`。按同表显示值相减（`8,175.3 − 7,076.4`）会得到 `1,098.9 us`，与 `1,098.8 us` 的 `0.1 us` 差异**可由先相减还是先舍入产生**，两者均约到 `0.429 us/步`。

## 二、`VF #2` `32B` 掩码窄写（`maskU8 StoreAlign`）与 `noinline VF` 阈值

1. **栅栏前 `4` 指令求逆 + `2×32B` `maskU8` 掩码窄写（`VF2_MASK32`）**：在 `[64, 128]` `dS` 双轴 `[32, 32]` 块量化微核 `VF #2` 中，在 `LocalMemBar<VEC_STORE, VEC_LOAD>()` 之前仅用 `4` 条矢量指令算出 `4` 个有效子块的倒数尺度 `invU`，随后构造前 `8` 通道（`32 B`）激活的 `MaskReg maskU8`，用 `StoreAlign(encDst, encU, maskU8)` 与 `StoreAlign(invDst, invU, maskU8)` 仅写出 **`2 × 32 B = 64 B`**（替代全宽 `2 × 256 B = 512 B` UB 写入，也省去栅栏后重算 `inv0..inv3` 的 `18` 条冗余算术指令）。相比 `C8` 每块净省 `14` 条 ALU 指令、相比主线基线每块净省 `448 B` UB 写流量且栈溢出指令由 `14` 降至 `10`、**数值 `100%` 逐位等价**，在 `Qwen 32K` 上纯核快 **`-77.4 us`**（`18.0077 -> 17.9303 ms`）、`SBH` 快 **`-34.7 us`**，在 `WAN 32760` 上纯核快 **`-19.2 us`**、`**SBH**` 快 **`-15.0 us`**。
2. **`noinline __simd_vf__` 调用税实测阈值**：在 `Qwen 32K`（每核 `16,448` 次微核调用）上，将热路径 `__simd_vf__` 包装器设为 `noinline` 以跨分支复用虽可节省 `414` 个 `SIMD_VF` 字（`9,073 -> 8,659`），但 `VECTOR_CALL` 与标量传参使纯核变慢 **`+88.5 us`**（`17.9480 -> 18.0365 ms`）、`SBH` 变慢 **`+61.4 us`**（约 **`5.4 ns/次`**）。**准则**：只要总 `SIMD_VF` 距 `15,400` 字悬崖仍有 `> 1,000` 字裕量，热循环微核必须保持 `inline`！

```cpp
// VF #2 保精度减指令范式（VF2_MASK32）：栅栏前 4 指令求逆 + 2x32B maskU8 StoreAlign 窄写
uint32_t activeLanes = 8U; // 仅写出前 8 个 float/uint32（32 Bytes 对齐最小粒度）
AscendC::MaskReg maskU8 = AscendC::Simt::CreateMask<float, AscendC::Simt::MaskPattern::P_FIRST>(activeLanes);
AscendC::Div(invU, oneVec, clampedScaleU, maskU8);          // 栅栏前仅算 1 次倒数
AscendC::StoreAlign(scaleScratchUb, encU, maskU8);          // 32B 窄写（省 224B 无效通道写）
AscendC::StoreAlign(invScratchUb, invU, maskU8);            // 32B 窄写（省栅栏后 18 条重复求逆）
AscendC::LocalMemBar<AscendC::MemBarType::VEC_STORE, AscendC::MemBarType::VEC_LOAD>();
// 栅栏后用 DIST_BRC_B32 直接广播加载 inv0..inv3 并完成 FP8 乘尺度转换
```

## 三、`Cast<fp8_e4m3fn_t>` 饱和陷阱与 `__mix__(1, 2)` 三项跨核契约

1. **`dav-c310` `Cast<fp8_e4m3fn_t, float, CastTrait{SatMode::SAT, CAST_RINT}>` 有限溢出变 `0x7F NaN` 陷阱**：
   - 与 `hifloat8_t` 在 `SatMode::SAT` 下会将有限大数饱和至最大有限值不同，在 `dav-c310`（`arch35`）上，即便 `CastTrait` 显式指定 `AscendC::Reg::SatMode::SAT` 与 `RoundMode::CAST_RINT`，`Cast<fp8_e4m3fn_t, float, qfagRint0>` 对 `x > 464.0f`（超过 `E4M3FN` 最大有限值 `448.0f` 半个尾数步长）的有限正数**不会饱和至 `0x7E`（`448.0f`），而是直接输出 `0x7F`（`E4M3FN NaN`）**！
   - **故障特征**：前向 `LSE` 以 `BF16` 存储时，向下舍入偶发令 `exp(S - LSE) * 256.0f` 落在 `(464.0f, 512.0f)`；省去 `Mins(x, 448.0f)` 会使 `P_fp8` 混入 `0x7F NaN`，进而污染 `dV = P^T @ dO`（在 `32K` 见证用例 `004` 上产生 `769,280` 个 `dV NaN`），而 `dQ/dK` 因 `dS` 使用动态 `E8M0` 块最大值缩放（恒 `<= 448.0f`）完全正常，普通均匀随机种子极难撞中。**必须无条件保留 `4× Mins(x, 448.0f)`，并在单测中构造 `LSE_perturbed = LSE - 0.85f` 强制触发 `P256 > 464.0f` 的正对照门禁！**
2. **三项实测捕获的 `__mix__(1, 2)` 隐蔽同步/接口缺陷**：
   - **`MakeMMParam` 参数错位**：第 `6` 参为 `cmatrixInitVal`（传 `true` 会在每步把常驻 `L0C` 累加器清零！），第 `7` 参才是 `isOutKFisrt`；常驻累加步（`step > 0`）必须传 `MakeMMParam(..., false, false)`。
   - **`ubGradBuf` 跨管线令牌抢占**：当 `ubGradBuf` 在内核主循环由 `PIPE_MTE3` 消费、而在波末由 `PIPE_V` 消费时，提前在 `PIPE_V` 发 `SetCrossCore<false>()` 会被前一步 `kpStep == nK2 - 1` 的 `WaitCrossCore<PIPE_MTE3>()` 抢走信用导致末块梯度丢失，波次切换处必须经 `PipeBarrier<PIPE_ALL>()` 隔离。
   - **跨外层波次常驻 `L1` 覆写竞争**：外层 `for (qWave)` 末尾必须在加载下一波常驻 `qL1/doL1/qtL1/dotL1` 前插入 `SetFlag/WaitFlag<MTE1_MTE2>`，否则下一波 `DataCopy(GM -> L1)` 会覆写上一波尚未排空的最后一次 `LoadData(L1 -> L0A/B)`。

## 验证信号

- 32 核 `msopprof` 与 `80-Hot` 对称 `ABBA`（独占 `P7` `1650 MHz`）确认：`r27_kv_vf`（`VF2_MASK32`）在全 4 组几何形状（`Qwen 32K`、`WAN 32760`、`Qwen 4K`、`WAN 4K GQA`）与 `FP64` 黄金参考对比 `6` 位有效数字 `rel_l2` 完全一致，且在 `Qwen 32K` 与 `WAN 32760` 上纯核较 `r26c` 快 **`-77.4 us` 与 `-19.2 us`**、较 `b8de07bc3` 快 **`-301.8 us` 与 `-211.4 us`**；同时完整量化了 `Q-Stationary` `4-UB`（`12.278 ms`）与 `3-UB`（`11.950 ms`）的 `PIPE_MTE3` 原子瓶颈（来源平台：Ascend 950；证据等级：artifact_verified）。
- `32K` 见证用例 `004` 因果对照确认：恢复 `4× Mins(x, 448.0f)` 将 `dV` 非有限元素由 `769,280` 降至 **`0`**，通过全部 **`36/36`** 梯度门禁（来源平台：Ascend 950；证据等级：artifact_verified）。

## 失效边界

1. **`Q-Stationary` 唯一可重新开启的硬件前提**：仅当未来目标芯片 `L0C` 容量 `>= 512 KiB`（可同时常驻 `dQ, dK, dV`）或采用 `D <= 64` 小头维使单步无需写出 `4` 块全局 `FP32` 原子累加时，`Q-Stationary` 才可能反超 `KV-Stationary`；在 `Ascend 950`（`256 KiB L0C`）`MXFP8 D=128` 下严禁启用。
2. **`maskU8` 掩码窄写的对齐前提**：`StoreAlign` 的目标 `UB` 偏移必须满足 `32 B` 对齐，且后续 `LoadAlign` / `DIST_BRC_B32` 仅读取前 `8` 个 `32-bit` 元素（`0..7` 通道）；若下游读取超过 `8` 个元素则需相应扩大 `activeLanes` 为 `8` 的整数倍。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`FlashAttentionGrad Q-Stationary vs KV-Stationary 256KiB L0C atomic asymmetry`、`ubGradBuf single-slot PIPE_MTE3 SetAtomicAdd serialization`、`StoreAlign maskU8 VF2_MASK32 scale inv pack`、`noinline simd_vf call overhead 90 us`、`Cast fp8_e4m3fn_t SatMode SAT Mins 448 E4M3FN NaN 0x7F`、`MakeMMParam cmatrixInitVal vs isOutKFisrt mix synchronization`

## 相关知识

- [Ascend 950 模调度与 PIPE_V 超可加协同及 Q 驻留原子拐点](rcms_modulo_schedule_pipev_synergy_and_q_stationary_crossover_950.md)：本卡所修订与扩展的前序卡片（提供 `Mode-4 {14, 11}` 早释、`dV0/dV1` 拆分与 `qtL1/Next2` 解耦基线）。
- [Ascend 950 Fixpipe 原子上限、互质错位与 VF 缓存悬崖](fixpipe_vs_mte3_atomic_ceiling_coprime_l2_swizzle_and_vf_icache_cliff_950.md)：`KV` 驻留下 `AIC PIPE_FIX` 对比 `AIV PIPE_MTE3` 原子带宽上限及 `0x21600 B` 互质步距，与本卡 `Q` 驻留四路原子瓶颈相互印证。
- [Ascend 950 原子写回：32B 对齐、MTE3 栅栏与 L2 错峰](../runtime/507035_atomic_add_datacopypad_32b_mte3_barrier_wave_l2_950.md)：`SetAtomicAdd<float>()` 的 `32B` 对齐、`PipeBarrier<PIPE_MTE3>()` 与 `SyncAll` 排空安全规范。
- 内置知识库参考（`[built-in]`）：`ops/ascendc/runbooks/precision/hifloat8_satmode_sat_cast_nan_0x00`（`hifloat8_t` 饱和语义对照）与 `ops/ascendc/runbooks/precision/mx_fp4_nan_device_e8m0_0xff_fp4_0x0`（`MX` 块量化非有限值传播机理）。
- [Ascend 950 VF 寄存器 Gather 广播、S/dP 早释相变拐点与 MTE3 队头阻塞定律](vf_reg_gather_pack_sdp_only_phase_boundary_and_mte3_hol_blocking_950.md)：在 VF #2 中用 0 基通道 AscendC::Reg::Gather 消除全部 UB 尺度暂存与 LocalMemBar（aiv_vec 再降 32~81 us），给出补回 Mins(448.0f) 后仅保留 Mode-4 {14,11} 早释的相变拐点，并定量证伪 1-dQ 互质混合卸载在单队列 PIPE_MTE3 上的队头阻塞（+243~+461 us）。
