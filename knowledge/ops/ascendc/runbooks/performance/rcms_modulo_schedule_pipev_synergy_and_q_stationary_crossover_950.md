---
type: Runbook
title: "Ascend 950 模调度与 PIPE_V 超可加协同及 Q 驻留原子拐点"
description: "基于 Ascend 950（dav-c310 / arch35）32 核 msopprof 与 19 波次硬件 X_S 探针（SLOTOBS1），揭示 CV 耦合算子两项规律及数值饱和修订准则：AIV PIPE_V 主导阴影下单改 AIC 模调度（r26ab）或单砍 PIPE_V 都会被反向等待与 FixPipe 墙吃掉，必须与 Mode-4 早释、dV0/dV1 驻留拆分、qtL1/Next2 MTE2 解耦联调；以及 256 KiB L0C 下切 Q 驻留的原子写翻倍拐点。"
tags:
  - task.optimization
  - topic.performance.analysis
  - topic.implementation.pipeline
  - topic.implementation.atomic
  - topic.architecture
  - topic.programming_model.execution_model.simd
status: draft
sources: []
created_at: "2026-11-27T07:35:00Z"
updated_at: "2026-12-10T03:51:00Z"
platforms:
  - "950"
---

# Ascend 950 模调度与 PIPE_V 超可加协同及 Q 驻留原子拐点

> **适用平台与版本**：Ascend 950（`dav-c310` / `arch35`，`32` AIC + `64` AIV 子核独占配置，`1650 MHz`）、CANN 9.2；实测覆盖 MXFP8 注意力反向（`D = 128`，含 `Qwen 1×16×32768×128` 因果 MHA、`WAN 1×5×32760×128` 非因果全注意力及 `4K` 短序列）。
>
> **来源与修订说明（2026-11-27）**：所有 `HiGHS` 资源受限模调度（`RCMS`）、19 波次硬件 `X_S` 探针（`SLOTOBS1`）、32 核 `msopprof` 与对称 `ABBA` 数据均来自物理卡实测。**版本修订（v2）**：（1）撤回初版“利用 `SatMode::SAT` 省去 `4× Mins(x, 448.0f)`”结论——独立见证用例（`32K` 因果用例 `004`）证实 `dav-c310` 上 `Cast<fp8_e4m3fn_t, float, qfagRint0>` 对 `> 464.0f` 的有限浮点溢出**不会饱和至 `448.0f`，而是直接编码为 `0x7F`（`E4M3FN NaN`）**，导致 `dV` 产生 `769,280` 个非有限值，必须无条件保留 `4× Mins(x, 448.0f)`；（2）补入 `256 KiB L0C` 下 `Q-Stationary` 硅上反例并收窄第 二 节适用条件；本卡以 `draft` 收录。

## 适用场景

1. **CV 双向紧耦合算子的多瓶颈协同破墙**：当 `msopprof` 显示 AIV `PIPE_V` 与 AIC `PIPE_FIX` 共主导（差距 `< 5%`），单点改调度全部看似零收益甚至轻微回退（`+0.05 ~ +0.18 ms`），而单改矢量微核又远未兑现理论周期收益、且伴随 `aiv_mte3` 反常上涨时。
2. **定位小头数非因果形状 `KV` 驻留的 `dQ` 原子写回税并避免 `Q` 驻留四路原子陷阱**：当 `B * N_kv <= 8` 非因果形状落后 `HiF8` `> 1 ms` 时，精确剥离 `AIC PIPE_FIX` `SetAtomicAdd<float>` 代价，并评估 `256 KiB` `L0C` 容量下 `KV` 驻留（`2` 块/步全局原子）对比 `Q` 驻留（`4` 块/步全局原子）的真实净收益。

## 一、`RCMS` 模调度与 `PIPE_V` 减指令的超可加耦合机制

### 1. 为什么单因子实验会给出“假阴性”与共享 `L1` 争用墙？

在 `KV` 驻留 `2×2` 象限主循环（每步 `Q2=256 × K2=256`）上，通过 19 波次无扰硬件 `SetFlag/WaitFlag<X_S>` 探针（`SLOTOBS1`，全核 `ABBA` 扰动仅 `-5.59 us` / `-0.05%`）与单因子正交剥离实验，定位出三条关键硬件耦合机制：

- **顺向 `AIV -> AIC` 槽位零阻塞，真正暴露等待在逆向 `AIC -> AIV`**：全部 `4` 条 `AIV -> AIC` `pairUb` 释放边均有 `150 ~ 908 ns` 提前富余（`32/32` 核 `0.00 ns` 阻塞）；真正卡住 `#1` 主瓶颈 `AIV PIPE_V` 的是**逆向 `AIC Fixpipe(dP) -> AIV VF WaitCrossCore`**，在每轮 `qi=0` 与 `qi=1` 分别暴露 **`+257.80 ns`** 与 **`+136.66 ns`** 空等（单核累计约 `966 us`），根因是上一轮末尾连跑 `dV0 + dV1` 以及中部 `538.6 ns` 的 `Fixpipe<GM>(dQ0)` 推迟了下一轮 `dP` 发射。
- **单改 `AIC` 模调度（`r26ab_rcms`）被 `PIPE_V` 阴影吞没**：不改任何 `VF` 指令（保持 `8,767` 实指令字 / `14,922` 对齐字），仅靠模调度把 AIC 每轮周期压低 `477 cyc/step` 后，由于 `AIV PIPE_V`（Qwen `14,502 us` > AIC `13,872 us`）仍为绝对主屋顶，AIC 只是每轮提早到达跨核栅栏空等 AIV（`WaitProbe` 跨核等待占比由 `0.38%` 升至 `0.69%`），端到端反而表观变慢 **`+0.104 ms`**（Qwen）/ **`+0.058 ms`**（WAN）。
- **单砍 `AIV PIPE_V`（`r26_pipev`）撞上未重排 AIC 墙与共享 `L1` 端口冲突**：保持 AIC 指令逐字节不变，仅缩减 `VF` 周期使 `aiv_vec` 骤降 **`-978.5 us`**（Qwen `14,506 -> 13,528 us`）/ **`-600.9 us`**（WAN `8,938 -> 8,337 us`）后，`aiv_vec` 反低于未重排的 `aic_fixpipe`（`13,528 < 13,642 us`），且缩短后的 AIV `CopyUbufToCbuf`（`UB -> L1`）恰好撞上 AIC `LoadData`（`L1 -> L0A/B`）密集读取窗口，`aiv_mte3` 因共享 `L1` 读写端口争用反涨 **`+96.1 us`**（`9,248.5 -> 9,344.6 us`），导致 `-978.5 us` 矢量缩减仅兑现 **`-198 us`**！

| 实验分支（`Qwen 1×16×32768×128` 因果 MHA，独占 `P7` `1650 MHz`） | 纯核 `ABBA` (`ms`) | `Δ` 基线 (`ms`) | `msopprof TaskDur (us)` | `aic_fixpipe (us)` | `aiv_vec (us)` | `aiv_mte3 (us)` | 物理机制判定 |
|---|---:|---:|---:|---:|---:|---:|---|
| **主线基线（`b8de07bc3`）** | `17.6898` | `0.0000` | `17,414.3` | `14,004.9` | `14,506.2` | `9,248.5` | `PIPE_V` 主导 + 逆向 `dP->VF` 暴露等待 |
| **单改 `RCMS` 模调度（`r26ab_rcms`）** | `17.7938` | `+0.1040` | `17,438.9` | `13,872.0` | `14,502.3` | `8,996.1` | 阴影管线早到空等（假阴性） |
| **单砍 `PIPE_V` 对照（`r26_pipev`，含不安全省 `Mins`）** | `17.4918` | `-0.1980` | `17,223.8` | `13,642.4` | `13,527.8` | `9,344.6` (`+96.1`) | 撞 AIC `FixPipe` 墙 + 共享 `L1` 争用 |
| **仅拆 `dV0` 不解耦 `MTE2`（`r26d_synergy`）** | `17.5905` | `-0.0993` | — | — | — | — | `MTE2` 仍被 `dV1` 门控，丢 `225 us` |
| **耦合诊断组（`r26c_synergy`，`MODE=15` 含省 `Mins` 缺陷）** | `17.3654` | `-0.3244` | `17,097.6` (`-316.7`) | `13,502.1` | `13,517.8` | `8,464.2` (`-784.3`) | 证明双屋顶齐降机理，但 `P256>464` 溢出致 `dV NaN` |

### 2. 无损四项正交耦合原语与 `Mins(448.0f)` 硬件红线

要释放超可加收益且严守数值有限性与 `arch35` 硬件约束（`L1 <= 512 KiB`、`L0C = 256 KiB`、`HardEvent <= 6`、`Mode-4 CrossCore ID <= 13`、单 `VF LOOPI <= 256` 字），必须采用以下四项**数值无损**原语组合：

1. **非对称 `(S, dP)` 跨核槽位早释（占用未保留 `Mode-4` 旗标 `{14, 11}`，配对 `+16 = {30, 27}`，总计 `12/13` 安全 ID）**：`pairTensor[0..8191]` 中的 `S` 在 `VF #1` 结束瞬间即生命周期终结，立即调用 `pairUb.SetCrossCore<false>()` 释放 AIC 下一轮 `Fixpipe(S)`（`S` 等待计数下降 `-30.0% ~ -34.4%`），而 `pairTensor[8192..16383]` 中的 `dP/dS` 复用区由 `VF #2` 结束后的 `CrossCoreSetFlag<4, PIPE_V>(14U/11U)` 独立保护 AIC `Fixpipe(dP)`。
2. **驻留 `l0cDv0 / l0cDv1` 奇偶半轮嵌入 `(dQ + dK)` `Fixpipe` 排空窗**：将 `Mmad(l0cDv0)` 前移至上半轮 `(dQ0 + dK1)` `Fixpipe` 排空期，将 `Mmad(l0cDv1)` 留在下半轮 `(dQ1 + dK0)` 排空期，但注意：**仅当 `PIPE_V` 已被安全压低至靠近 `AIC Fixpipe` 屋顶时才启用该拆分**；若保留 `4× Mins(448.0f)` 的同时仍残留高开销 `C8` 求逆（`+18` 条后置指令），`PIPE_V` 重新高于 `AIC Fixpipe`，盲目叠加 `C8 + dV` 拆分会在单卡 `SBH` 上回退 `+0.211 ms`（`20.953 -> 21.164 ms`）。
3. **`qtL1 / Next2` 与 `dotL1` 的 `MTE2` 生命周期解耦（`4/6` `HardEvent` ID）**：新增 `qtMte1To2Evt / qtMte2To1Evt`；在 `dK0` 完成 `L1 -> L0B` 装载后立即释放 `qtL1` 与 `Next2 Q/dO` 预取，而 `dQ0` 仅依赖常驻 `ktL1` 与 `dsKvL1`，无需等待 `dotL1 / qtL1`（漏做此项损失 `225 us`）。
4. **数值无损 `VF` 压缩：保留 `VF #1` `4× Mins(x, 448.0f)` + `VF #2` `32B` 掩码窄写（`maskU8 StoreAlign`）+ 非因果尾模板合并**：严禁删除 `Cast<fp8_e4m3fn_t, float, qfagRint0>` 前的 `4× Mins(x0..x3, 448.0f)`；改用 `VF #2` 栅栏前 `4` 指令求逆 `invU` + `2×32B` `maskU8` 窄写（`VF2_MASK32`，`0` 数值差异，相比 `C8` 净减 `14` 条指令/子块，实测在 `Qwen 32K` 与 `WAN 32760` 上再快 **`-77.4 us`** 与 **`-19.2 us`**）配合非因果 `COL_TAIL_MODE 1,2,3 -> 4U` 合并。

```cpp
// Mode-4 非保留旗标 {14, 11} 解耦早释 + VF #1 强制保留 4x Mins(x, 448.0f) 防 E4M3FN 0x7F NaN：
// [VF #1 内部硬红线] 即使 qfagRint0 声明了 SatMode::SAT，dav-c310 对 fp8_e4m3fn_t > 464.0f 仍输出 0x7F NaN！
AscendC::Mins(p0, p0, 448.0f, maskFull); // x0..x3 四路必须无条件保留钳位！
AscendC::Cast<fp8_e4m3fn_t, float, qfagRint0>(pFp8_0, p0, maskFull);

// [AIV 侧] VF #1 读完 S 后立即归还 S 半槽信用，VF #2 用 32B maskU8 窄写读完 dS 后归还 dP 半槽信用：
S2FastFusedPDsP256AndColMaxVF<...>(sAddr, dpAddr, ...);
pairUb.SetCrossCore<false>();                           // 提前 ~700 周期释放 AIC Fixpipe(S)
AscendC::PipeBarrier<PIPE_V>();
S2FastSquareScalePackAndCast64x128VF(dpAddr, ...);      // VF2_MASK32: 4-op invU + 2x32B StoreAlign(..., maskU8)
const uint16_t dpFreeId = (aivDpToggle == 0U) ? 14U : 11U;
aivDpToggle ^= 1U;
AscendC::CrossCoreSetFlag<4, PIPE_V>(dpFreeId);
```

## 二、小头数非因果形状的 `dQ` 原子税拆解与 `Q` 驻留反例修订

在 `WAN 1×5×32760×128` 非因果全注意力上，32 核 `msopprof` 精确拆解证明 `KV-Stationary` 落后 `HiF8` 的主因确系 **`AIC PIPE_FIX` `SetAtomicAdd<float>(dQ)` 原子税（`+1,330.7 us`）与 `dQ` 工作区双遍扫描（`~340 us`）**，而非 `MXFP8` 矢量量化本身（`aiv_vec = 8,325.8 us` 仅超出 `7,943.8 us` `Cube` 屋顶 `+382 us`）：

| 算子与驻留范式（`WAN 1×5×32760×128` 非因果，独占 `P7`） | 纯核耗时 (`ms`) | `aic_cube (us)` | `aic_fixpipe (us)` | `aiv_vec (us)` | `aiv_mte3 (us)` | 全局原子写块数/轮 | 结果判定 |
|---|---:|---:|---:|---:|---:|---:|:---:|
| **`HiF8` 原生 `Q-Stationary`（非 MX 归约路径）** | **`9.488 ~ 10.003`** | `7,943.8` | **`7,063.7`** | `6,380.2` | `5,529.5` | **`0`（片上直出）** | 参考下界 |
| **`MXFP8 KV-Stationary`（`2` 块 `dQ` 全局原子/轮）** | **`10.778 ~ 11.099`** | `7,943.8` | `8,377.5` | `8,352.1` | **`5,304.8`** | **`2`（`dQ0, dQ1` = `80.0 MiB`，单张 `1×5×32768×128×4 B = 83,886,080 B`）** | **当前最优** |
| **`MXFP8 Q-Stationary`（`3-UB/1-GM` 对比 `4-UB/0-GM`）** | **`11.950 ~ 12.278`** | `7,943.8` | **`6,756.9 ~ 7,649.8`** | `8,288.1` | **`7,076.4 ~ 8,175.3`** | **`4`（`dK0..dV1` = `160.0 MiB`，两张 `2 × 83,886,080 B = 167,772,160 B`）** | **实测证伪** |

**修订后的驻留选型判据（为何不能在 `256 KiB L0C` 的 `MXFP8` 上切 `Q-Stationary`）**：
- 初版推断“切换 `Q-Stationary` 把 `dK/dV` 分摊给空闲 `PIPE_MTE3` 即可追平 `HiF8`”已在硅上**被定量证伪**：虽然 `Q-Stationary` 确实如预测将 `aic_fixpipe` 压低 **`-1,620.5 us`**（`8,377.5 -> 6,756.9 us`，甚至低于 `HiF8` 的 `7,063.7 us`）且 `L2` 命中率高达 `97.96% / 98.25%`，但由于 `256 KiB` `L0C` 仅够容纳 `2` 块常驻 `[128, 128]` 归约槽加 `2` 块动态 `S/dP`，`Q-Stationary` 被迫每轮向外做 **`4` 块全局 `FP32` 原子加（`dK0, dK1, dV0, dV1` = `160.0 MiB`）**，而 `KV-Stationary` 将 `dV0, dV1` 常驻 `L0C`（`0` 写回）、将 `dK0, dK1` 写入每核私有 `16 MB` L2 缓冲（`0` 跨核原子冲突），每轮仅做 **`2` 块全局原子加（`dQ0, dQ1` = `80.0 MiB`）**。翻倍的全局原子流量与单槽 `32 KiB` `ubGradBuf` 串行等待使 `aiv_mte3` 暴涨 **`+1,771 ~ +2,870 us`**，端到端净慢 `+0.83 ~ +1.16 ms`（完整证明见关联卡片 `q_stationary_l2_workspace_overflow_mte3_atomic_and_vf_mask32_950.md`）。

## 验证信号

- **数值因果对照（`32K` 因果见证用例 `004`）**：`MODE=15`（省去 `4× Mins(x, 448.0f)`）在 `4/4` 次独立运行中于 `dV` 产生完全复现的 **`769,280` 个 `NaN`**（`dQ/dK` 全通过）；**仅恢复该 `4` 条 `Mins(x0..x3, 448.0f)`** 而保持其余 `MODE=15` 改动不变后，`4` 次捕获非有限元素降为 **`0`**，`36/36` 项梯度校验（对比固定 `FP64` 与归档参考）**100% 通过**（来源平台：Ascend 950；证据等级：artifact_verified）。
- **协同与微核实测（独占 `P7` `1650 MHz`）**：`r26_mode0_chk` 与 `b8de07bc3` 编译产物逐字节一致（`SHA-256 = a7d6e7e8c1fd...`）；在耦合基础上引入零数值误差的 `VF2_MASK32`（`r27_kv_vf`）在 `Qwen 32K` 因果与 `WAN 32760` 非因果上相比 `r26c` 再快 **`-77.4 us`（纯核）/ `-34.7 us`（`SBH`）** 与 **`-19.2 us`（纯核）/ `-15.0 us`（`SBH`）**（来源平台：Ascend 950；证据等级：artifact_verified）。

## 失效边界

1. **`Cast<fp8_e4m3fn_t, float>` 严禁依赖 `SatMode::SAT` 省略 `Mins(x, 448.0f)`（硬性红线）**：在 `dav-c310`（`arch35`）上，即使 `CastTrait` 显式配置 `AscendC::Reg::SatMode::SAT` 与 `RoundMode::CAST_RINT`，`float -> fp8_e4m3fn_t` 对 `> 464.0f` 的有限值输入**仍会生成 `0x7F`（`E4M3FN NaN`）而非 `0x7E`（`448.0f`）**！只要上游采用 `BF16` 保存 `LSE`，舍入误差就可能令 `exp(S - LSE) * 256.0f > 464.0f`，必须在 `Cast` 前无条件执行 `Mins(x, 448.0f)`，并在门禁中加入 `LSE - delta` 越界正对照测试。
2. **`Mode-4` 跨核旗标禁区（严禁触碰 `{1, 12, 13}`）**：`__mix__(1, 2)` 内核中 `flagId = 1`（及 `+16 = 17`）被 `DataCopy(GM -> L1)` 硬件保留，`{12, 13}` 被 `SyncAll<false>()` 占用；仅能从 `{0, 2..11, 14, 15}` 空闲集合（如 `{14, 11}`）分配，并在 Phase 1 出入口严格配对预充与排空信用。
3. **`256 KiB L0C` 且 32 核已饱和（`totalK2Tasks >= 2 * nCores` 且非极端高分组小 `KV`）时禁止启用 `Q-Stationary`**：在多波次核饱和形状（如 `WAN 32760` `20` 波次、`16K/32K` MHA）上，`Q-Stationary` 的 `4` 路全局 `FP32` 原子归约在全部 `UB/GM` 分流比（`0..4`）下均慢于 `KV-Stationary`；仅当短 `Skv` 或高分组比 GQA（如 `4K×4K GQA 16:2` 因果，`totalK2Tasks < 2 * nCores`）导致 `S2` 核心饥饿或无法跨波次配平因果列时，才按受控不等式切入单阶段 `S1`（详见下方多形状泛化关联卡片）。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`RCMS modulo scheduling PIPE_V super-additive synergy`、`Mode-4 flagIds 11 14 asymmetric S dP CrossCore release`、`shared L1 CopyUbufToCbuf LoadData MTE3 MTE1 port contention`、`Cast fp8_e4m3fn_t SatMode SAT non-saturation 448 Mins E4M3FN NaN`、`KV-Stationary vs Q-Stationary FixPipe SetAtomicAdd dQ crossover`、`SLOTOBS1 reverse dP to VF CrossCore exposed wait`

## 相关知识

- [Ascend 950 Q 驻留四路原子瓶颈、VF 掩码压缩与 E4M3 饱和陷阱](q_stationary_l2_workspace_overflow_mte3_atomic_and_vf_mask32_950.md)：给出本卡第 二 节 `Q-Stationary` 全分割证伪的 32 核 `msopprof` 完整证据、`VF2_MASK32` `32B` 掩码窄写实现、`noinline VF` 开销阈值及 `E4M3FN` `0x7F NaN` 硬件机制。
- [Ascend 950 Fixpipe 原子上限、互质错位与 VF 缓存悬崖](fixpipe_vs_mte3_atomic_ceiling_coprime_l2_swizzle_and_vf_icache_cliff_950.md)：阐明 `KV` 驻留下 `AIC PIPE_FIX` 对比 `AIV PIPE_MTE3` 的原子端口带宽差距与 `< 15,400` 字 `SIMD_VF` 悬崖。
- [Ascend 950 注意力反向：KV 驻留 L1 与 UB 直写消除中间工作区](cv_coupled_backward_s2_stationary_ub_to_l1_950.md)：本卡所基于的 `S2`（`KV`）驻留双缓冲流水基线与基础 `Mode-4` 跨核旗标分配表。
- 内置知识库参考（`[built-in]`）：`ops/ascendc/runbooks/precision/hifloat8_satmode_sat_cast_nan_0x00`（`hifloat8_t` 在 `SatMode::SAT` 下对有限溢出饱和、仅将输入 `NaN` 映射为 `0x00`，与本卡揭示的 `fp8_e4m3fn_t` 有限溢出变 `0x7F NaN` 形成关键对照）及 `ops/catlass/operators/direct/transformer/attention/flash_attention_grad_flash_attention_grad_patterns`。
- [Ascend 950 VF 寄存器 Gather 广播、S/dP 早释相变拐点与 MTE3 队头阻塞定律](vf_reg_gather_pack_sdp_only_phase_boundary_and_mte3_hol_blocking_950.md)：在 VF #2 中用 0 基通道 AscendC::Reg::Gather 消除全部 UB 尺度暂存与 LocalMemBar（aiv_vec 再降 32~81 us），给出补回 Mins(448.0f) 后仅保留 Mode-4 {14,11} 早释的相变拐点，并定量证伪 1-dQ 互质混合卸载在单队列 PIPE_MTE3 上的队头阻塞（+243~+461 us）。
- [Ascend 950 因果互补波次均衡、KV 饥饿 S1 路由与拼接双轴量化](causal_complementary_wave_balance_s1_kv_starvation_and_concat_sbh_quant_950.md)：补齐 `totalK2Tasks < 2*nCores` / 高分组 GQA（如 `4K×4K GQA 16:2` 因果）下 `S1 Q-Stationary` 反超 `S2` `1.47x` 的受控准入边界，以及 `2K–8K` 因果互补波次均衡（`1.77x`）与 `[Q,dO,K,V]` 单次拼接双轴打包；漏看会在短中因果块遭遇 `1.94x` 模偏斜或在低 KV 头 GQA 上陷入核心饥饿。
