---
type: Runbook
title: "Ascend 950 MXFP8 注意力前向 unitFlag=3U 与 FixpipeMass 早解耦超可加协同及 3U->0U 尾部回退"
description: "基于 Ascend 950DT（dav-c310，32 AIC / 64 AIV，1650 MHz 锁频）CANN 9.1.0 实卡 4 臂消融（MXFP8 QuantFlashAttn 前向 D=128，零 Host/ABI 改动），给出三项 Cube/Fixpipe 流水法则：仅开 unitFlag=3U 会被 FixpipeMass 队头阻塞锁住收益（qwen_16kx32k 与 wan_32760 两形状）、叠加 FixpipeMass 早解耦与 L0B 重排才解锁，以及 3U->0U 尾部回退。"
tags:
  - task.optimization
  - topic.performance.analysis
  - topic.implementation.pipeline
  - topic.implementation.synchronization
  - topic.memory
status: draft
sources: []
created_at: "2026-11-30T12:20:00Z"
updated_at: "2026-12-10T03:51:00Z"
platforms:
  - "950"
aliases:
- FlashAttention
---

# Ascend 950 MXFP8 注意力前向 `unitFlag=3U` 与 `FixpipeMass` 早解耦超可加协同及 `3U->0U` 尾部回退

> **适用平台与实测范围**：Ascend 950DT（`Ascend950DT_9582`，`dav-c310` / `arch35`，`32` AIC / `64` AIV，`1650 MHz` 锁频控温）、CANN `9.1.0`、AscendC (`-xasc`, `FixpipeParamsC310<CO2Layout::ROW_MAJOR>`)。实测工作负载为 **MXFP8 `QuantFlashAttn` `B036-v3` 前向核（`D = 128`，`mBaseSize = 128`, `s2BaseSize = 512`, `baseK = 256`）**，覆盖 `qwen_16kx32k_unmasked`（`1×16×16384×32768×128`）、`qwen_32k_causal`（`1×16×32768×32768×128`）、`wan_32760_unmasked`（`1×5×32760×32760×128`，含 `248-key` 非整块尾块）及 `3` 组冒烟/尾部精度形状（`smoke_1k_unmasked`、`smoke_1k_causal`、`smoke_760_tail`）。
>
> **来源说明（2026-11-30）**：源码实现与双开关消融补丁取自 `mxfp8-fa-fag` 分支 `go01/fwd-b036-unitflag3@5f2c69c68`（`attention/quant_flash_attn/op_kernel/arch35/quant_flash_attn_block_cube_mxfp8.h`）；4 臂 `1650 MHz` 交替 `ABCD-DCBA` `msprof PipeUtilization`、`ABBA` 计时、静态 `solve-bb-dag` 报告与全量 `0-ULP` 精度门禁均来自独占实卡闭环验证（按治理规范以 `draft` 收录）。

## 适用场景

1. **在 Ascend 950DT MXFP8 注意力前向（带 Cube 侧量化 `P` 行质量计算 `Mass = P @ 1`）上开启 `SetMMRowMajor()` + `unitFlag=3U` 后，收益微弱且 `msprof` 显示 `aic_fixpipe_ratio` 钉死 `0.986–0.993`**：需要诊断 `PIPE_FIX` 队头串行化根因，并通过 `FixpipeMass` 早解耦与 `V[1]->l0b1` 重叠释放超可加协同收益。
2. **需要在同一 Cube 核内同时处理窄列 `n=16` 两步 K 累加（`Mass`）与运行期混合满块/部分尾块（如 `S = 32760` 的 `248-key` 尾块或 `S = 760`）**：需要明确 `2U->3U` 与运行期动态回退 `3U->0U` + 显式 `HardEvent::M_FIX` 的硬件安全契约，避免 L0C 512B 标志位错配导致挂死。

## 一、为何单开 `unitFlag=3U` 会被 `99.3%` Fixpipe 队头串行化锁死

在原版 `B036-v3`（`arm_00_base`）中，每个 `BMM2` 满块按 `k=0` 和 `k=1`（`baseK = 256`）两步计算 `PV`（`128×128` FP32 写入 `mm2ResL0C`）和量化 `P` 行质量 `Mass = P @ 1`（`128×16` FP32 写入不相交的 `mm2MassL0C` `[64K..72K)`），原调度存在两处隐藏瓶颈：

1. **L0B 串行重载瓶颈**：原调度在 `PV(k=0)` 期间将 `ones` 装入 `l0b1`，做完 `Mass(k=0)` 和 `Mass(k=1)` 后，再等待 `l0b1` 释放并将 `32 KiB` 的 `V[1]` 重新搬入 `l0b1`（`128 ns` 暴露在 `PV(k=1)` 之前）。
2. **`PIPE_FIX` 队头阻塞（Head-of-Line Serialization）**：原调度把 `FixpipeMm2(PV)` 排在 `FixpipeMass` 之前，统一在 `PV(k=1)` 之后发射。当只打开 `QFA_FWD_UNITFLAG=1`（`arm_10_uf_only`）时：
   - 尽管 `Mass(k=1)` 在 `PV(k=1)` **之前**就已写完 `mm2MassL0C` 并置好 `unitFlag=3U` 位，但 `FixpipeMm2(PV)` 排在 `PIPE_FIX` 队列前端提前挂载轮询 `PV(k=1)` 的 unit-flag 位，**将已就绪的 `8 KiB` `FixpipeMass` 死死堵在 `FixpipeMm2` 之后**；
   - `msprof` 实测 `aic_fixpipe_ratio` 从 `0.744` 直接飙升至 **`0.993`**（`qwen_16kx32k_unmasked`，`7,168.8 us / 7,222.7 us`）和 **`0.986`**（`wan_32760_unmasked`），端到端耗时仅小幅下降 `-101.9 us`（`-1.39%`）与 `-66.1 us`（`-1.44%`）。

## 二、`unitFlag=3U` + `FixpipeMass` 早解耦 + `V[1]->l0b1` 重叠的超可加协同机理

`arm_11_full`（`QFA_FWD_UNITFLAG=1, QFA_FWD_DECOUPLE_MASS=1`）在零额外片上 SRAM、零 Host/ABI 改动、零 AIV VF 改动（`vf_r232 = 0 B`）前提下，按 5 步重排 `BMM2` 满块：

1. **Step 1 — `PV(k=0)`（`l0a0=P[0], l0b0=V[0]`）**：发射 `Mmad(mm2ResL0C, l0a0, l0b0, unitFlag=2U)`，随后立即发出 `l0b0.Set<HardEvent::M_MTE1>()`，精准围栏后续 `l0b0` 重载。
2. **Step 2 — 隐藏双 `32 KiB` 搬入与 `8 KiB` 轻重载**：在 `PV(k=0)`（`~339 ns`）运行期间，**同时**将 `P[1]->l0a1`（`32 KiB`）和 `V[1]->l0b1`（`32 KiB`，`128 ns`）预装完毕（共 `256 ns < 339 ns` 全隐藏）；仅等 `PV(k=0)` 读完 `l0b0` 后，向 `l0b0` 轻量重载 `ones`（`8 KiB`，`32 ns` vs 原方案 `V[1]` `128 ns`，每 tile 净省 `96 ns`）。顺序 `PIPE_MTE1` 保证单次 `l0b0.Set/Wait<MTE1_M>()` 同时使 `l0a1/l0b1/l0b0` 对 `PIPE_M` 可见。
3. **Step 3 — `Mass` 两步累加（`n=16`, `2U->3U`）并早释 `(l0a0, l0b0)`**：执行 `Mmad(mm2MassL0C, l0a0, l0b0, cmatrixInitVal=true, unitFlag=2U)` 与 `Mmad(mm2MassL0C, l0a1, l0b0, cmatrixInitVal=false, unitFlag=3U)`，随即释放 `l0a0` 和 `l0b0`，让下一轮 `BMM1(sub=0)` 的 `K[0]+Q` 预取在 `PV(k=1)` 期间并发隐藏。
4. **Step 4 — `FixpipeMass` 早解耦（`earlyMassDrained = true`）**：紧跟 `Mass(k=1)` 完成 `CrossCoreWaitFlag(CC_MM2_FREE)` 并立刻发射 `FixpipeMass(ubBmm2MassBuf_, mm2MassL0C, unitFlag=3U)`，使 `8 KiB` 行质量搬出立即借助 `Mass(k=1)` 的 512B unit-flag 位在 `PV(k=1)` 期间排空 `PIPE_FIX`，**不再堵在 `FixpipeMm2` 之后**。
5. **Step 5 — `PV(k=1)` 零 `MTE1` 等待接力**：执行 `Mmad(mm2ResL0C, l0a1, l0b1, cmatrixInitVal=false, unitFlag=3U)`，随后 `FixpipeMm2(ubBmm2ResBuf_, mm2ResL0C, unitFlag=3U)` 直接流式跟进，无需再发 `CrossCoreWaitFlag` 与重复 `FixpipeMass`。

### 锁频 `1650 MHz` 4 臂 `ABCD-DCBA` `msprof` 实测对照

| 形状（`1650 MHz` `msprof` 6 行中位数） | `arm_00_base` (`0/0`) | `arm_10_uf_only` (`1/0`) | `arm_01_dm_only` (`0/1`) | **`arm_11_full` (`1/1`)** | 线性叠加预期 vs 实测 | **超可加协同** | `aic_fixpipe_ratio` (`base -> uf -> full`) |
|---|---:|---:|---:|---:|---:|---:|---|
| **`qwen_16kx32k_unmasked`** | `7,324.6 us` | `7,222.7 us` (`-101.9`) | `7,111.7 us` (`-212.9`) | **`6,868.7 us` (`-455.9 us / -6.22%`)** | `-314.8` vs `-455.9 us` | **`+141.1 us`** | `0.744 -> 0.993 -> 0.911` |
| **`wan_32760_unmasked` (含 `248-key` 尾块)** | `4,577.1 us` | `4,511.0 us` (`-66.1`) | `4,455.3 us` (`-121.8`) | **`4,284.8 us` (`-292.3 us / -6.39%`)** | `-187.9` vs `-292.3 us` | **`+104.4 us`** | `0.745 -> 0.986 -> 0.957` |
| **`qwen_32k_causal`** | `7,546.3 us` | `7,426.9 us` (`-119.4`) | `7,223.2 us` (`-323.1`) | **`7,163.1 us` (`-383.2 us / -5.08%`)** | `-442.5` vs `-383.2 us` | `-59.3 us`（受 `aiv_vec 94%` 与因果负载约束） | `0.740 -> 0.969 -> 0.881` |

- **关键 PMU 归因**：在 `qwen_16kx32k_unmasked` 上，`arm_11_full` 将 `aic_fixpipe_ratio` 从 `arm_10_uf_only` 的 `0.993` 压降至 `0.911`（`7,168.8 -> 6,255.5 us`，实降 `-913.3 us`），同时 `aic_mac_ratio` 从 `0.833` 升至 **`0.864`**、`aiv_vec_ratio` 从 `0.895` 升至 **`0.953`**（`aiv_vec_time` 恒定 `~6,546 us`），证明 Cube/Fixpipe 气泡被真实压缩至贴近 `PIPE_V` 下界。

## 三、`n=16` `Mass` `2U->3U` 与运行时满块 `3U` 到部分尾块 `0U` 安全契约

1. **窄列 `n=16` `Mass` 的 512B 块协议对齐**：
   - 当 `mBaseSize = 128`, `massMmad.n = MASS_UB_STRIDE = 16`（FP32，共 `128×16×4 = 8,192 B` = `16` 个完整的 `512 B` L0C 分形块）时，`Mmad` 写入与 `FixpipeMass(nSize=16, mSize=128)` 读取覆盖**完全相同的 512B 块集合**；第 1 步 `k=0` 设 `unitFlag=2U`（置忙保持不发布），第 2 步 `k=1` 与 `FixpipeMass` 同设 `unitFlag=3U`（写完即发布、读完即清零）。
   - **回退路径严禁启用 `unitFlag=3U`**：当进入非快速 `cubeMassOn` 回退分支时，`Mmad` 宽度为 `MASS_MM_N = 32`（`16 KiB`），而 `FixpipeMass` 仅搬出 `nSize = 16`（`8 KiB`）——若此时开 `unitFlag=3U`，剩余 `8 KiB` 块的 unit-flag 位永不被消费清零，后续复用 L0C 必挂死！必须通过 `const bool useUnitFlag = UseUnitFlag(runInfo) && (!cubeMassOn || fastMassPath);` 强制锁定在 `unitFlag=0U` + 显式 `HardEvent::M_FIX`。
2. **运行时动态 `3U -> 0U` 尾部切换（`UseUnitFlag(runInfo)`）**：
   - 门控条件：`ENABLE_UNIT_FLAG && runInfo.actMSize == mBaseSize && runInfo.actSingleLoopS2Size == s2BaseSize && constInfo_.dSizeV == dVBaseSize`（其中编译期要求 `!PAGE_ATTENTION && !HAS_V_TAIL && isDAligned` 及 `mBaseSize / s2SplitSize / dVBaseSize` 均为 16 的倍数）。
   - 只要前面所有满块（`useUnitFlag == true`）的 `Mmad(3U)` 与对应 `Fixpipe(3U)` 严格 1:1 消费完毕并将全部 512B 标志位复位回 `0`，同一核内随后的非整块尾部（如 `wan_32760_unmasked` 的 `248-key` 尾块与 `smoke_760_tail`）即可无缝切换为 `useUnitFlag == false`（`unitFlag=0U` + 显式 `SetFlag/WaitFlag<HardEvent::M_FIX>`），**无需额外全核栅栏即可实现 0 挂死**。
   - 核入口/出口仍须严格执行 `CTRL[51]` 保存/恢复（`GetCtrlSpr<51, 51>()`）、`SetMMRowMajor()` 与 `SetFixPipeConfig(ufResetView, true)` + `PipeBarrier<PIPE_ALL>()`。

## 验证信号

- **全量精度与混合尾部 0 挂死门禁**：`6` 形状 × `4` 臂 = `24/24` 运行全部 `OK`（含 `wan_32760_unmasked` `248-key` 尾块、`smoke_760_tail` 非整块及 `qwen_32k_causal`/`qwen_16kx32k_unmasked`），`0` 非有限值，所有 `4` 臂的 **`O`（BF16）与 `softmax_lse`（FP32）均为 `0-ULP` 逐位一致**（`o_max_bf16_ulp = 0`, `o_diff_elems = 0`, `lse_diff_elems = 0`）（来源平台：Ascend 950；证据等级：artifact_verified）。
- **静态与硅上性能证据**：`solve-bb-dag` 证实 4 臂 `vf_r232 = 0 B`（`aic_r94 = 3384 B`, `aiv_r94 = 9488 B`, `icache_cliff_safe = true`, `hard_trap_507035_safe = true`）；独占 `1650 MHz` 交替 `ABCD-DCBA` `msprof` 证实 `arm_11_full` 达成 `qwen_16kx32k_unmasked` **`6.8687 ms`**（`-455.9 us / -6.22%`，`+141.1 us` 超可加）、`wan_32760_unmasked` **`4.2848 ms`**（`-292.3 us / -6.39%`，`+104.4 us` 超可加）、`qwen_32k_causal` **`7.1631 ms`**（`-383.2 us / -5.08%`），`ABBA` 事件计时同向复现（`6.9387 / 4.3114 / 7.2930 ms`）（来源平台：Ascend 950；证据等级：artifact_verified）。

## 失效边界

1. **已测与未测范围**：本卡结论仅在 **Ascend 950DT（`32` AIC / `64` AIV，`1650 MHz`）、CANN `9.1.0`、MXFP8 `QuantFlashAttn` `B036-v3` 前向（`D = 128`, `mBaseSize = 128`, `s2BaseSize = 512`, `baseK = 256`, `!PAGE_ATTENTION && !HAS_V_TAIL`）** 上实测验证；未在 `D != 128`、`PageAttention`、`HAS_V_TAIL=true`、BF16/FP16 前向或 CANN 9.2/9.3+ 上复测。
2. **因果形状下的超可加退化区间**：在 `qwen_32k_causal` 上，`arm_11_full` 虽然仍是绝对最快（`7,163.1 us`，比 `arm_00_base` 快 `-383.2 us / -5.08%`、比单因子 `arm_01_dm_only` 快 `-60.1 us`），但由于 `aiv_vec_ratio` 已达 `0.940`（`6,733 us`）且因果短行负载削弱了连续满块比例，双因子组合呈现 `-59.3 us` 的次可加（`-383.2 us` vs 线性叠加 `-442.5 us`），不可把非因果的 `+104..+141 us` 超可加幅度线性外推到高 `PIPE_V` 占比的因果场景。
3. **512B 包围盒不匹配即挂死红线**：任何 `Mmad` 输出与 `Fixpipe` 读取范围不严格相等的场景（如部分 `M`/`S2`/`Dv` 尾块、或 `MASS_MM_N=32` 写入搭配 `FixpipeMass nSize=16` 读取）都严禁开启 `unitFlag=3U`，必须动态回退至 `unitFlag=0U` + 显式 `HardEvent::M_FIX`。
4. **`CTRL[51]` 与初始复位红线**：遗漏 `CTRL[51]` 保存/恢复或 `SetFixPipeConfig(ufResetView, true)` + `PipeBarrier<PIPE_ALL>()` 会污染同流后续默认列主序 Cube 核，或在脏标志位上直接卡死。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`MXFP8 FlashAttention forward B036-v3 unitFlag=3U FixpipeMass decoupling super-additive`、`PIPE_FIX head-of-line serialization aic_fixpipe_ratio 0.993 to 0.911 FixpipeMass early drain`、`V[1] to l0b1 overlap PV(k=0) ones to l0b0 reload 8 KiB 32 ns`、`n=16 Mass 2-step K-accum unitFlag 2U to 3U mm2MassL0C`、`runtime unitFlag 3U to 0U partial-tile tail transition UseUnitFlag 248-key 0 hangs`、`QFA_FWD_UNITFLAG QFA_FWD_DECOUPLE_MASS 4-arm bisection 0-ULP bit-exact`

## 相关知识

- [Ascend 950 MXFP8 FAG S2 unitFlag=3U Fixpipe PMU 假饱和、VF 展开 VReg 争抢与跨 K2 持久流水](s2_unitflag3_fixpipe_pmu_vf_unroll_vreg_and_cross_k2_persist_950.md)：对比反向 `S2` 核中 `unitFlag=3U` 引起的 PMU 等待挂载假饱和（`0.802->0.958`）与跨 `qpStep` 累加器 `unitFlag=0U` 排除规则；本卡补充前向双 `Fixpipe`（`PV + Mass`）队列下的真实 `PIPE_FIX` 队头串行化（`0.993`）及其早解耦破局方法。
- [MXFP8 注意力前反向：FP32 LSE 与量化 P 行质量分母契约](../precision/mxfp8_fa_forward_row_sum_lse_vs_quant_p_mass_contract_950.md)：解释前向 `Mass = P @ 1` 行质量分母的精度语义与前反向对齐约束。
- 内置知识库参考（`[built-in]`）：`ops/ascendc/guides/blaze/tensor_api_unit_flag_reference_contract`（提供 `unitFlag=2/3` 基础 L0C 512B 同步协议契约）。
