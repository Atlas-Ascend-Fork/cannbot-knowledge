---
type: Runbook
title: "Ascend 950 MXFP8 FAG S2 unitFlag=3U Fixpipe PMU 假饱和、VF 展开 VReg 争抢与跨 K2 持久流水"
description: "基于 Ascend 950DT（dav-c310，32 AIC / 64 AIV，1650 MHz）CANN 9.2 实卡 4 臂消融与跨 K2 持久流水配对评测（MXFP8 FlashAttentionGrad S2，D=128）：unitFlag=3U 下 msprof/msopprof 的 aic_fixpipe_ratio 跃升是 PMU 提前挂载假象而非硬件饱和，跨 qpStep 累加器 l0cDv0/l0cDv1 必须留在 unitFlag=0U 配显式 M_FIX。"
tags:
  - task.optimization
  - topic.performance.analysis
  - topic.implementation.pipeline
  - topic.implementation.synchronization
  - topic.memory
  - topic.programming_model.execution_model.simd
status: draft
sources: []
created_at: "2026-11-30T11:30:00Z"
updated_at: "2026-12-10T03:51:00Z"
platforms:
  - "950"
---

# Ascend 950 MXFP8 FAG S2 `unitFlag=3U` Fixpipe PMU 假饱和、VF 展开 VReg 争抢与跨 K2 持久流水

> **适用平台与实测范围**：Ascend 950DT（`Ascend950DT_9582`，`dav-c310` / `arch35`，`32` AIC / `64` AIV，`1650 MHz` 锁频控温）、CANN `9.2`、AscendC (`-xasc`, `__simd_vf__` + `FixpipeParamsC310<CO2Layout::ROW_MAJOR>`)。实测工作负载为 **MXFP8 `FlashAttentionGrad` `S2` 反向核（`D = 128`）**，覆盖 `qwen_32k_h16_causal`（`1×16×32768×128`）、`qwen_32k_h32_causal`（`1×32×32768×128`）、`wan_32760_h5_unmasked`（`1×5×32760×128`）、`gqa_32k_16x2_causal`（`tG = 8`）及 `6` 组小尺寸/尾部精度形状与 `4` 场景 `P256 > 464.0f` NaN 压力门禁。
>
> **来源说明（2026-11-30）**：源码与构建清单取自 `mxfp8-fa-fag` 分支 `go01/r37a-s2-unitflag-regpack@b9c8fe986`（基础提交 `dd6a7e523`）与 `go01/r37b-s2-cross-k2-persist@a646aed85`；4 臂 `1650 MHz` 消融 `msprof`/`msopprof`、静态 `solve-bb-dag` 报告、`160/160` 离散事件调度形式化校验与全量精度/NaN 门禁均来自独占实卡闭环验证（按治理规范以 `draft` 收录）。

## 适用场景

1. **在 Ascend 950DT 启用 `SetMMRowMajor()` + `unitFlag=3U` 后，`msprof`/`msopprof` 显示 `aic_fixpipe_ratio` 暴涨至 `0.95+`**：需要判断这究竟是硬件 Fixpipe 真饱和天花板，还是 `unitFlag=3U` 提前挂载等待 L0C 512B 块标志位造成的 PMU 计数假象，并明确多步 L0C 累加器（`cmatrixInitVal=false`）的安全契约。
2. **用 `solve-bb-dag` 优化 `__simd_vf__` 微核循环展开并看到静态 `II*` 与 `dyn_span` 下降、且 `vf_r232 == 0 B`（零溢出）**：需要警惕 `dav-c310` 物理 VReg 端口争抢导致真机 `aiv_vec` 反慢的负对照风险。
3. **在片上 SRAM 接近满载（`L1 = 508,928 / 524,288 B`、`UB = 253,440 / 253,952 B`、`L0C = 262,144 / 262,144 B`、`CrossCore = 10/10`）的 CV 紧耦合反向核上进一步压缩跨块气泡**：需要零额外字节跨 `K2` 持久流水方案及其在高 `tG` GQA 形状下的标量开销权衡。

## 一、`SetMMRowMajor()` + `unitFlag=3U` 的 `aic_fixpipe_ratio` PMU 假饱和陷阱与 `cmatrixInitVal=false` 排除契约

### 1. 硬件同步契约与 `cmatrixInitVal=false` 排除规则

在 `MXFP8 FAG S2` 中，每个 `qpStep` 包含 `12` 对 1:1 对应的 `Mmad -> Fixpipe<CO2Layout::ROW_MAJOR>`（`S`/`dP` 与 `dQ0`/`dK1`/`dQ1`/`dK0`）以及 `2` 组跨 `qpStep` 持久驻留 L0C 的累加器（`l0cDv0`/`l0cDv1`，首步 `cmatrixInitVal=true`，后续全部 `cmatrixInitVal=false`）：

- **入口/出口寄存器保存与复位**：`unitFlag=3U` 搭配 `CO2Layout::ROW_MAJOR` `Fixpipe` 时，AIC 入口必须先保存 `CTRL[51]`（`AscendC::GetCtrlSpr<51, 51>() != 0`），调用 `AscendC::SetMMRowMajor()` 使 Cube 遍历序与行主序搬出对齐，随后执行 `AscendC::SetFixPipeConfig(ufResetView, true)` + `AscendC::PipeBarrier<PIPE_ALL>()` 清零 L0C 全部 512B unit-flag 位；退出核前按保存值恢复 `SetMMColumnMajor()` / `SetMMRowMajor()`。
- **严禁对 `cmatrixInitVal=false` 跨步累加器使用 `unitFlag=3U`**：`l0cDv0`/`l0cDv1` 在多个 `qpStep` 间持续累加、仅在 `K2` 尾声搬出一次；若对中间步设为 `unitFlag=3U`，会在未累加完时提前置位触发错误消费或死锁。**必须将 `l0cDv0`/`l0cDv1` 保持 `unitFlag=0U` 并保留显式 `HardEvent::M_FIX`**，仅对 `1:1` 立即消费的 `12` 对 `Mmad+Fixpipe` 开启 `unitFlag=3U`（并移除这 `12` 对上的显式 `HardEvent::M_FIX`）。

### 2. `aic_fixpipe_ratio` 从 `0.802 -> 0.958` 的 PMU 提前挂载等待假象

在 Ascend 950DT `1650 MHz` 锁频 4 臂消融（`r37a_base` vs `r37a_nouf` vs `r37a_full` vs `r37a_nounroll`）上，开启 `QFAG_S2_UNITFLAG=1` 后 `msopprof` / `msprof` 呈现剧烈反直觉的 PMU 读数：

| 消融臂（`1650 MHz`） | 开关 (`UF / RP / UN`) | H16 `msopprof` (`us`) | H16 `aic_fixpipe` (`us` / `ratio`) | H16 `aiv_vec` (`us`) | H32 `msprof` (`us`) | WAN `msprof` (`us`) |
|---|---|---:|---:|---:|---:|---:|
| `r37a_base` | `0 / 0 / 0` | `17,394.1` | `13,956.1` (`0.802`) | `14,474.0` | `36,687.6` | `10,625.0` |
| `r37a_nouf` | `0 / 1 / 1` | `17,409.2` (`+15.1`) | `13,970.3` (`0.802`) | `14,552.0` | `36,604.5` (`-83.1`) | `10,619.2` (`-5.9`) |
| `r37a_full` | `1 / 1 / 1` | `17,284.1` (`-110.0`) | `16,557.0` (`0.958`) | `14,549.0` | `36,540.0` (`-147.5`) | `10,560.6` (`-64.4`) |
| **`r37a_nounroll` (胜出)** | **`1 / 1 / 0`** | **`17,173.8` (`-220.3`)** | **`16,447.1` (`0.958`)** | **`14,386.6` (`-87.4`)** | **`36,252.0` (`-435.5`)** | **`10,484.8` (`-140.3`)** |

- **机理解释**：使用显式 `HardEvent::M_FIX`（`UF=0`）时，标量发射单元在 `Mmad` 整块写完后才派发 `Fixpipe`，因此 `PIPE_FIX` 仅在搬运期间计入忙时长（`0.802` / `13,956 us`）。改用 `unitFlag=3U` 后，`Fixpipe` 与 `Mmad` 同步提前派发并驻留在 `PIPE_FIX` 队列上逐 512B 块轮询 unit-flag 位——**硬件 PMU 将这部分与 `Mmad` 重叠的挂载等待周期一并计入 `aic_fixpipe_time`**，导致表观 `aic_fixpipe_time` 暴涨 `+2,491 us`、`aic_fixpipe_ratio` 飙升至 `0.958`，而真实 `aic_cube_time` 严格恒定（`12,759.66 us`）且端到端核耗时净省 **`-220.3 us`（H16）/ `-435.5 us`（H32）/ `-140.3 us`（WAN）**！
- **工程判据**：启用 `unitFlag=3U` 后**禁止再用 `aic_fixpipe_ratio > 0.90` 作为 Fixpipe 真饱和判定**；必须以真实总耗时（`aic_time` / `Task Duration`）与 `aic_fixpipe_active_bw` 联判。

## 二、`dav-c310` VF 展开 VReg 争抢回退：`solve-bb-dag` 乐观 `II*` 与真机反演（负对照）

在 `r37a_full`（`QFAG_S2_VF_UNROLL=1`）中，我们对 `VF #1`（拆分 `p2/p3` 与双 `vmax0b/vmax1b` 累加器，保留全部 `4× Mins(448.0f)`）和 `VF #2`（4 行展开，循环迭代 `16 -> 8`）做展开，先用静态 `solve-bb-dag` 校验 `dav-c310` ELF：

- **静态求解器乐观预测（`vf_r232 = 0 B` 零溢出）**：
  - `VF #1`（主形态 `211 -> 219` 字）：`solve-bb-dag` 预测 `modulo_ii_cyc` `51 -> 50`、`critical_path_lower_bound_cyc` `78 -> 66`、`hierarchical_dynamic_span_cyc` **`1812 -> 1756 cyc`（`-56 cyc`）**，其余特化形态降 `-52 ~ -92 cyc`，`peak_live_v_regs` 由 `20 -> 22`（`< 32` 物理上限，`SAFE_ZERO_SPILL`）。
  - `VF #2`（4 行展开 `113 -> 161` 字）：每 2 行等效 `II` 由 `14 -> 12 cyc`（`trip=16, II=14` -> `trip=8, II=24`），`dyn_span` **`635 -> 621 cyc`（`-14 cyc`）**，`peak_live_v_regs` 由 `11 -> 14`。
  - 全 ELF VF 字数净增 `+208` 字（`10,116 -> 10,324` 字，`166` 个 VF 子程序）。
- **真机 `1650 MHz` 单因子对照（`r37a_full` vs `r37a_nounroll`）全面回退**：
  - `qwen_32k_h16_causal` `msopprof`：**`17,173.8 -> 17,284.1 us`（`+110.3 us` 回退）**，其中 **`aiv_vec_time` 恶化 `+162.3 us`（`14,386.6 -> 14,549.0 us`）**、`aic_mte2` 拉长 `+113.6 us`；
  - `qwen_32k_h32_causal` `msprof`：**`36,252.0 -> 36,540.0 us`（`+288.0 us` 回退）**；
  - `wan_32760_h5_unmasked` `msprof`：**`10,484.8 -> 10,560.6 us`（`+75.9 us` 回退）**。
- **硬件机理与法则**：`solve-bb-dag` 假设理想无体冲突向量寄存器堆、按 `VALU` 端口数线性外推 `II*`；而在真实 `dav-c310` 硬件上，在已处于 `VALU` 饱和的紧凑 VF 内将活跃 VReg 从 `20` 推至 `22`（并扩大指令字 `+208` 字），会放大物理 VReg 读端口/bank 冲突与记分牌发射停顿，即使 `vf_r232 == 0 B`（完全无栈溢出）也会导致 `aiv_vec` 净退化。因此 **任何以增加活跃 VReg 换取 `1~2 cyc` 静态 `II*` 收益的 VF 展开必须经过真机单因子消融，未获正收益即刻剪枝（固定 `QFAG_S2_VF_UNROLL=0`）**。

## 三、零额外 SRAM 跨 `K2` / 跨 GQA-Head 持久流水（R37b）与高 `tG` 标量约束

在 `r37a_nounroll`（`UF=1, RP=1, UN=0`）已占满 `L1 = 508,928 / 524,288 B`、`L0C = 262,144 / 262,144 B`、`UB = 253,440 / 253,952 B` 与 `10/10` CrossCore 标志的前提下，`R37b`（`QFAG_S2_CROSS_K2_PERSIST=1`）通过**零额外片上字节**设计消除跨 `K2` 切换冷启动与尾声排空气泡：

1. **AIC 跨 `K2` 预取与尾声交错**：在当前 `K2` 末 `qpStep` 利用空闲 `AIC PIPE_MTE2` 提前预取下一 `K2` 的 `K/V` 与第 `0/1` 步 `Q/dO`（并在末次 `dQ MTE1` 后立即预取下一 `KT`）；在 `Fixpipe(l0cDv0)` 与 `Fixpipe(l0cDv1)` 之间交错发射下一 `K2` 第 `0` 步 `qi=0` 的 `[S|dP]`（严格受限于 `<= 2` 个空闲 `ubSDpPairBufs` 信用，零死锁）。
2. **AIV 零 `PipeBarrier<PIPE_ALL>` 互斥复用尾声**：以显式 `HardEvent::MTE3_MTE2` 取代任务尾全局 `PipeBarrier<PIPE_ALL>()`，将 `dK0/dK1` Cast+GM 写回与 AIC `dV0/dV1` Mmad 重叠；复用 `dsSlabAll`（`4 × 8,320 = 33,280 B`）构造 **256B 对齐且字节完全不相交** 的 `bf16Slot0 = [0, 16384)` 与 `bf16Slot1 = [16640, 33024)`，使上一 `K2` 的 `dvGm[1]` MTE3 写回与下一 `K2` 第 `0` 步 `qi=0` 的 `ds_qi0 = [0, 16640)` VF 计算并发执行；将第 `0` 步 AIV 序言拆分，使 `qi=0` `UB->L1` 与 `qi=1` VF 并行并提前唤醒 AIC `dQ0`。
3. **`1650 MHz` 配对实测与高 `tG` GQA 标量约束（`r37b_persist` vs `r37a_win` / `r37a_base`）**：

| 形状（`1650 MHz` 锁频） | `r37a_base` (`us`) | `r37a_win` (`us`) | `r37b_persist` (`us`) | vs `r37a_win` | vs `r37a_base` | 关键 PMU 归因 |
|---|---:|---:|---:|---:|---:|---|
| **`qwen_32k_h16_causal` (`msopprof`)** | `17,394.1` | `17,188.3` | **`17,154.3`** | **`-34.0 us`** | **`-239.7 us`** | `aic_mte2 -534.1 us` (`5968.5->5434.4`), `aiv_mte2 -124.5 us` (`1083.0->958.6`), `aic_s +125.9`, `aiv_s +157.4` |
| **`qwen_32k_h16_causal` (`msprof`)** | `17,736.3` | `17,512.3` | **`17,467.1`** | **`-45.2 us`** | **`-269.2 us`** | 全片上零增重，纯 `S2` 新纪录 |
| **`qwen_32k_h32_causal` (`msprof`)** | `36,687.6` | `36,336.5` | **`36,205.0`** | **`-131.5 us`** | **`-482.5 us`** | 长任务链摊薄标量开销，收益放大至 `-131.5 us` |
| **`wan_32760_h5_unmasked` (`msprof`)** | `10,625.0` | `10,518.9` | **`10,506.2`** | **`-12.6 us`** | **`-118.8 us`** | 非因果高占空下仍稳定净胜 |
| **`gqa_32k_16x2_causal` (`msprof`, `tG=8`)** | — | **`17,580.4`** | `17,639.4` | **`+59.0 us`（退化）** | — | 高 `tG` 下跨头切换标量分支（`aic_s/aiv_s`）抵消预取收益 |

## 验证信号

- **R37a 精度与 4 臂消融**：`32/32`（`4` 形状 × `4` 臂全精度 + `4` 场景 × `4` 臂 `P256 > 464.0f` NaN 压力门禁）全部 PASS，`0` 非有限值，`dK/dV` 全量 `0-ULP`；胜出臂 `r37a_nounroll`（`UF=1, RP=1, UN=0`）刷新 `H16 17,173.8 us`（`-220.3 us`）、`H32 36,252.0 us`（`-435.5 us`）、`WAN 10,484.8 us`（`-140.3 us`），负对照 `QFAG_S2_VF_UNROLL=1` 退化 `+110.3 us`（H16）/ `+288.0 us`（H32）并已剪枝（来源平台：Ascend 950；证据等级：artifact_verified）。
- **R37b 形式化调度与硅上验证**：13 硬件管线离散事件模型 `160/160` 对抗运行 **`0` 竞争 / `0` 死锁 / `0` 标志泄漏**；实卡 `14/14` 精度及 NaN-witness 全通过（`10` 形状含单块 `256`、非整 `320` 尾块与 `4K/8K/32K` GQA + `4` NaN 压力场景，`0` 非有限值，`dK/dV` 在 `13/14` 保持 `0-ULP` 且全部 `<=1-ULP`，`dQ` 跨核原子 `<=1-ULP`）；`H16` `msopprof` 达 **`17,154.3 us`**（`-239.7 us` vs 基线）、`H16` `msprof` **`17,467.1 us`**（`-269.2 us`）、`H32` `msprof` **`36,205.0 us`**（`-482.5 us`）、`WAN` `msprof` **`10,506.2 us`**（`-118.8 us`）（来源平台：Ascend 950；证据等级：artifact_verified）。

## 失效边界

1. **已测与未测范围（严格限定）**：上述实测仅在 **Ascend 950DT（`32` AIC / `64` AIV，`1650 MHz`）、CANN `9.2`、AscendC `-xasc`、MXFP8 `FlashAttentionGrad` `S2`（`D = 128`，纯核 `S2` 路径）** 上验证；**未在** BF16/FP16 注意力反向、24/28-AIC SKU、`D != 128`、或 CANN 9.3+ 编译器版本上复测，不得跨 dtype/架构直接照搬耗时增量。
2. **`unitFlag=3U` 累加器与状态寄存器红线**：任何跨步 L0C 累加（`cmatrixInitVal=false`）若误开 `unitFlag=3U` 将导致读到未完成部分和或硬件挂死；且 AIC 核入口若未保存/恢复 `CTRL[51]` 或遗漏 `SetFixPipeConfig(ufResetView, true)` + `PipeBarrier<PIPE_ALL>()`，会污染同流后续依赖默认 `SetMMColumnMajor()` 的算子。
3. **VF 展开负对照的适用前提**：`QFAG_S2_VF_UNROLL=1` 回退发生在已 `VALU` 饱和且活跃 VReg 处于 `20 -> 22` 高位区的 `MXFP8` 双轴量化 VF；若某算子 VF 活跃 VReg 远低于 `16` 且受标量循环开销主导（而非 `VALU` 端口饱和），仍需按真机单因子消融实测判定，不可将"禁止一切 VF 展开"泛化为绝对规则。
4. **跨 `K2` 持久流水的高 `tG` GQA 退化区间**：在 `gqa_32k_16x2_causal`（`tG = N_q / N_kv = 8`）上，由于单个 `K2` 任务需串联更多 GQA 头切换分支，R37b 引入的 `aic_scalar`（`+125.9 us`）与 `aiv_scalar`（`+157.4 us`）开销超过 `MTE2` 预取掩盖收益，端到端 `msprof` 反慢 **`+59.0 us`**（`17,580.4 -> 17,639.4 us`）。工程部署若需兼顾高 `tG` GQA 与 `1:1` MHA，建议按 `tG`（如仅 `tG <= 2` 或高 `activeQPs` 启用）或对内层 GQA 跨头状态做常量折叠门控。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`unitFlag=3U SetMMRowMajor aic_fixpipe_ratio 0.958 PMU wait-arming artifact`、`cmatrixInitVal=false L0C accumulator unitFlag=0U exclusion l0cDv0 l0cDv1`、`dav-c310 VF unroll vreg contention regression solve-bb-dag optimistic II aiv_vec`、`QFAG_S2_VF_UNROLL=1 +110.3 us H16 +288.0 us H32 negative control`、`MXFP8 FAG S2 cross-K2 persistent pipelining +0 B L1 UB aic_mte2 -534 us`、`cross-K2 persist high tG GQA scalar overhead +59 us gqa_32k_16x2`

## 相关知识

- [Ascend 950 VF 寄存器 Gather 广播、S/dP 早释相变拐点与 MTE3 队头阻塞定律](vf_reg_gather_pack_sdp_only_phase_boundary_and_mte3_hol_blocking_950.md)：若未先完成 `VF2_REGPACK` 寄存器级 `Gather` 消除 UB 暂存往返，直接做本卡的 `unitFlag=3U` 与跨 `K2` 持久流水会被额外 `aiv_vec` 与 `SMEM_BAR` 气泡掩盖收益。
- [Ascend 950 模调度与 PIPE_V 超可加协同及 Q 驻留原子拐点](rcms_modulo_schedule_pipev_synergy_and_q_stationary_crossover_950.md)：提供 `S2` 核 `Mode-4` 跨核信用与 `PIPE_V` 协同基线；若忽略其 `Mins(448.0f)` 保护红线，仅追求本卡的 `VF` 循环压缩会触发 `E4M3FN 0x7F NaN` 回归。
- 内置知识库参考（`[built-in]`）：`ops/ascendc/guides/blaze/tensor_api_unit_flag_reference_contract` 与 `ops/ascendc/apis/simd_api/basic_api/cube_compute_isasi/mmad_compute_aux_config/set_mm_column_major_set_mm_row_major`（提供 `unitFlag=2/3` 与 `SetMMRowMajor` 基础 API 契约；漏读 `CTRL[51]` 方向匹配约束会导致 `CO2Layout::ROW_MAJOR` 搬出与 Cube 遍历序错位）。
