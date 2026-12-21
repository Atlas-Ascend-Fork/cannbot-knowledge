---
type: Runbook
title: "Ascend 950 Fixpipe 原子上限、互质错位与 VF 缓存悬崖"
description: "基于 Ascend 950（dav-c310）32 核 msopprof 硬件剖面，给出 CV 耦合算子三项性能准则：AIC PIPE_FIX 的原子端口带宽远高于兼顾 CopyUbufToCbuf 的 AIV PIPE_MTE3，故严禁把高流量 FP32 原子归约卸载到 MTE3；用 0x21600 B 错位步距在 512 B 扇区序号层互质打散 32 核 L2 切片锁步；以及死守 SIMD_VF 字数上限避免 VF ICache 失效。"
tags:
  - task.optimization
  - topic.performance.analysis
  - topic.implementation.atomic
  - topic.implementation.pipeline
  - topic.memory
  - topic.programming_model.execution_model.simd
status: draft
sources: []
created_at: "2026-11-26T16:20:00Z"
updated_at: "2026-12-10T03:51:00Z"
platforms:
  - "950"
aliases:
- "15400"
- "14346"
---

# Ascend 950 Fixpipe 原子上限、互质错位与 VF 缓存悬崖

> **适用平台与版本**：Ascend 950（`dav-c310` / `arch35`，`32` AIC + `64` AIV 子核活跃配置，`1650 MHz`）、CANN 9.2；实测覆盖 MXFP8 单遍 `KV` 驻留注意力反向（`D = 128`，覆盖 `S = 16384 ~ 32768` 全注意力与因果 MHA/GQA 七组几何形态）。
>
> **来源说明（2026-11-26）**：32 核 `msopprof` 流水拆解、`L2` 最低命中率、反汇编 `SIMD_VF` 字数及 4 轮对称 ABBA 端到端数据均来自 `Ascend 950` 硬件实测，因原始工程与采集产物暂无法匿名公开获取，本卡按治理规范以 `draft` 收录。

## 适用场景

- 在 `Ascend 950`（`dav-c310`）CV 紧耦合融合内核中，AIC 同时使用 `Fixpipe` 向 AIV `UB` 直传中间矩阵（`L0C -> UB SPLIT_M`）并向全局工作区执行跨核 `FP32` 原子归约（`L0C -> GM SetAtomicAdd<float>`，如 `S2` 驻留下的 `dQ` 累加），而 AIV `PIPE_MTE3` 同时承担 `CopyUbufToCbuf`（`UB -> L1`）跨核流式回送。
- `msopprof` 观察到 `aic_fixpipe` 与 `v0_vec` 并列高占比（约 `80%` 任务时长），需要判断应否将 `L0C -> GM` 原子写卸载至 `64` 个 AIV 的 `PIPE_MTE3`，或定位 `L2` 切片冲突与微核膨胀引发的非线性回退。

## 三项实测硬件机制与调优准则

### 1. `AIC PIPE_FIX`（`~115 GB/s/核`）对比 `AIV PIPE_MTE3`（`~62.7 GB/s/子核`）原子带宽上限

在 `B=1, S=32760, N=5, D=128` 全注意力（每核 `2,560` 个 `Q` 对步、单核 `L0C -> GM` 原子写出 `327,680 KB`）的 32 核 `msopprof` 对照实验中，精确分离出两条硬件原子路径的真实带宽与流水耦合代价：

| 原子归约路径方案 | `Task Dur (us)` | `v0_vec (us)` | `aic_fixpipe (us)` | `v0_mte3 (us)` | `L0C->GM (KB)` | `L2_min (%)` | 结果判定 |
|---|---:|---:|---:|---:|---:|---:|:---:|
| **保留 `AIC PIPE_FIX`（`L0C -> GM` 原子加）** | **`10,760.5`** | `8,916.6` | `8,685.8` | `5,596.2` | `327,680` | `74.36%` | **推荐保留** |
| **卸载至 `64` AIV `PIPE_MTE3`（`L0C -> UB -> GM`）** | **`11,362.1`**（`+601.6`） | `8,917.5` | `7,084.8`（`-1,601.0`） | **`8,358.0`**（`+2,761.8`） | `0` | `61.63%` | **严禁采用** |

**硬件根因拆解**：
- **内生端口带宽差距**：剥离每步 `10` 次 `Fixpipe(L0C -> UB SPLIT_M, 64 KiB)` 固定的 `7,084.8 us`（`0.277 us/次`）后，每步 `2` 次 `Fixpipe(L0C -> GM SetAtomicAdd<float>, 64 KiB)` 相对同形 `L0C -> UB` 的**净增量**为 **`1,615.3 us`**（`0.315 us/次`）；叠加 `0.277 us/次` 基准后**每次总耗时 `0.592 us`**（`5,120` 次合计 **`~3.03 ms`**），折合单 AIC **`~111–127 GB/s`** 内生原子端口带宽，且完全隐藏在同期的 `v0_vec = 8,917 us` 阴影之下。注意三个数的口径不同：`1,615.3 us` 是**净增量**，`0.592 us/次` 与 `~3.03 ms` 是**含基准的总耗时**，不可混用；
- **`PIPE_MTE3` 跨核供给串行阻塞**：将同一批 `dQ` 原子加改为 `Fixpipe(L0C -> UB)` 交由配对 AIV 在 `PIPE_MTE3` 上执行 `SetAtomicAdd<float>()` 后，单个 AIV 子核 `PIPE_MTE3` 的 `FP32` 原子吞吐仅约 **`62.7 GB/s`**（单侧卸载 `+1,338 us`、双块全卸载 **`+2,761.8 us`**），并且直接排在下一轮 `CopyUbufToCbuf`（`UB -> L1`）跨核流式搬运与 `SetCrossCore` 握手之前，反过来饿死 AIC `Cube`，端到端净慢 **`+0.55 ~ +0.59 ms`**。

### 2. 零额外显存的互质块步距错位（`0x21600 B = 267 × 512 B`）打散 32 核 `L2` 锁步

在 `S = 32768, D = 128` 下，默认紧凑 `FP32` `dQ` 累加工作区每个 `256` 行 `Q` 对（`qp`）跨距恰好为 `256 × 128 × 4 B = 131,072 B = 2^17 B`（单头 `16 MiB = 2^24 B`）。当 `32` 个 AIC 核同时遍历不同 `qp` 或不同头时，地址低位对 2 的幂 `L2` 切片/原子 Bank 同余，因果 `32K` MHA 下 `L2_min` 跌至 **`50.11%`**：
- **复用工作区富余空间（`+0 B` Host 额外申请）**：将每核独占 `dK` 暂存区步距从 `512 KiB`（`2^19 B`）收紧为与 `32` 互质的 **`132 KiB`（`33 × 4 KiB`）** 后，宿主已分配工作区内天然释放出充足富余字节；
- **注入奇互质 `512 B` 扇区步距**：在工作区富余上限内，将每个 `qp`（`4` 个 `64×128` 子块）的物理跨距从 `32,768` 个 `float`（`256 × 512 B`）扩为 **`34,176` 个 `float`（`0x21600 B = 267 × 512 B`，次选 `32,896` 个 `float = 257 × 512 B`）**，并在每头末尾追加 `128` 个 `float`（`512 B`）偏移。因 `gcd(267, 32) == 1` 且严格保持 `512 B` L2 扇区对齐，彻底打散 32 核跨 `qp` / 跨头锁步，将因果 `32K` MHA 的 `L2_min` 从 **`50.11%` 拉升至 `70.96%`**（同时验证 `aic_fixpipe = 8,696.5 us` 确系单核端口物理上限而非 `L2` 冲突所致）。

```cpp
// 1) 在已有工作区预算内零扩容启用互质 qp 步距（34,176 floats = 0x21600 B = 267 * 512 B）：
const uint32_t nQ2 = (nSqBlk + 1U) / 2U;
const uint64_t dkCoprimeBytes  = static_cast<uint64_t>(nCores) * 33ULL * 1024ULL * sizeof(float); // 132 KiB/核
const uint64_t dkReservedBytes = static_cast<uint64_t>(nCores) * 8ULL * 16384ULL * sizeof(float); // 原 512 KiB/核
const uint64_t maxDqBytes = dqAccBytes + ((dkReservedBytes > dkCoprimeBytes) ? (dkReservedBytes - dkCoprimeBytes) : 0ULL);

uint64_t dqQpPitchFloats = 32768ULL; // 默认 256 * 512 B (2^17 B)
uint64_t dqHeadFloats    = static_cast<uint64_t>(s1Pad128) * 128ULL;
bool useDqSwizzle        = false;

const uint64_t candHeadFloats = static_cast<uint64_t>(nQ2) * 34176ULL + 128ULL; // 267*512 B/qp + 512 B/head
const uint64_t candBytes = ((static_cast<uint64_t>(tB) * tN * candHeadFloats * sizeof(float)) + 511ULL) & ~511ULL;
if (candBytes <= maxDqBytes) {
    useDqSwizzle    = true;
    dqQpPitchFloats = 34176ULL;
    dqHeadFloats    = candHeadFloats;
}

// 2) 清零、AIC Fixpipe 原子累加与最终归约读回统一使用同一地址映射（4 个 64x128 子块共享一个 qp 槽）：
__aicore__ inline uint64_t MapDqBlk64Offset(
    uint64_t blk64, uint32_t blocks64PerHead,
    uint64_t dqHeadFloats, uint64_t dqQpPitchFloats, bool useSwizzle) {
    if (!useSwizzle) {
        return blk64 * 8192ULL;
    }
    const uint64_t bn = blk64 / blocks64PerHead;
    const uint32_t blkInHead = static_cast<uint32_t>(blk64 % blocks64PerHead);
    return bn * dqHeadFloats +
           static_cast<uint64_t>(blkInHead >> 2U) * dqQpPitchFloats +
           static_cast<uint64_t>(blkInHead & 3U) * 8192ULL;
}
```

### 3. 已测内核配置下 `SIMD_VF ~15,400` 字 I-Cache 性能悬崖、尾模板合并与单块即时释放

除 `16,384` 字（`64 KB`）的编译静默丢段硬红线（触发 `507035`）外，在**本卡已测的 32 核 `dav-c310` 融合 MXFP8 反向内核配置**下，实测在 **`~15,400` 条 32-bit 指令字**附近观察到一道陡峭的 **SIMT `VF` 指令缓存（I-Cache）性能退化拐点**（该具体字数阈值取决于当前核内活跃 `VF` 工作集与循环体调用频度，跨算子复用时应作为经验警戒线并结合 `msopprof` 实测确认，不可视作全芯片固定硬件常数）：
- **越界退化实测**：为双块配对展开新增专用融合 `__simd_vf__` 核使总 `SIMD_VF` 从 `14,922` 字增至 **`15,690` 字**（仍低于 `16,384` 字、`0` 寄存器溢出、`0` 运行报错），内核时延却因 `VF` I-Cache 颠簸暴涨 **`+3.26 ~ +5.09 ms`**；此外即便不增 `VF` 字数（保持 `14,922` 字），在 AIV 侧同时持有两块 `[ki=0, ki=1]` 跨核 `[S|dP]` `UB` 槽位后再统一调用 `SetCrossCore<false>()` 也会推迟槽位归还，使 `aic_fixpipe` 反向受阻净慢 **`+0.27 ~ +0.32 ms`**（`10,774.9 -> 11,081.2 us`）。
- **零精度损失缩减 `VF` 体积（`-576` 字）**：无因果掩码分支下，满块快速路径走编译期特化 `<false, false, false, 0U>`，而其余列尾特化实例 `<false, false, false, 1U/2U/3U>` 可统一合并至通用动态行列边界实例 **`<false, true, false, 4U>`**，直接削减 `SIMD_VF` 指令字数 **`14,922 -> 14,346` 字**（`-576` 字，距 `15,400` 字悬崖留出 `> 1,050` 字安全裕量），并将 AIV 标量栈帧 `CFA` 从 `7,488 B` 降至 **`7,432 B`**（`VSST = VSLD = VGATHERB = 0`）。
- **单块即时释放与非因果 `WAVE_L2` 扩展**：对满块非因果子块逐单块调用零分支运行器并在单块计算完立即执行 `pairUb.SetCrossCore<false>()`，同时将波次错峰条件从 `tG > 1U` 扩展至 `((tG > 1U) || (!isCausal))`，可将 `aiv_scalar` 占用率从 **`17%` 压至 `13%`**，并将 `16K×32K` 非因果全注意力的 `L2_min` 从 `85.59%` 提升至 **`92.65%`**。

```cpp
// 合并低频非因果尾块模板实例（COL_TAIL_MODE 1U/2U/3U -> 通用边界模式 4U），净省 576 条 VF 指令：
if (!needCausalMask) {
    if ((validRows == 64U) && (validCols == 128U)) {
        // 99%+ 热路径：满块 64x128 零掩码编译期快路径
        RunFusedSoftmaxGradAndColMaxVF<false, false, false, 0U>(..., softmaxScale);
    } else {
        // 统一路由至动态 (validRows, validCols) 尾块实例，消除 1U/2U/3U 三份重复模板膨胀
        RunFusedSoftmaxGradAndColMaxVF<false, true, false, 4U>(..., softmaxScale, validRows, validCols);
    }
}
```

## 验证信号

- 32 核 `msopprof` 对比确认：保留 `AIC PIPE_FIX` `L0C -> GM` 原子加（`10,760.5 us`）相比卸载至 `64` AIV `PIPE_MTE3`（`11,362.1 us`，`v0_mte3` 从 `5,596.2` 暴涨至 `8,358.0 us`）规避了 **`+0.60 ms`** 的 `UB -> L1` 串行阻塞退化（来源平台：Ascend 950；证据等级：artifact_verified）。
- 启用零额外工作区的 `0x21600 B`（`34,176` `float`）互质 `qp` 步距结合外层 `MTE2` 连续预取与 `VF` 尾模板合并（`SIMD_VF = 14,346` 字、`0` 栈溢出）后，因果 `32K` MHA 的 `L2_min` 由 **`50.11%` 提升至 `70.96%`**，且跨全部 7 组长序列几何形态在 4 轮对称 `A -> B -> B -> A` 整调用评测中取得 **7/7 双轮一致净加速**（相对主线基线净快 **`0.002 ~ 0.347 ms`**，其中 `24` 头 `16K` 快 `0.154 ms`、`16` 头 `32K` 因果快 `0.139 ms`、`16:2` GQA `32K` 快 `0.347 ms`），`dK / dV` 100% 逐位一致（`0` ULP）、`dQ <= 2` BF16 ULP（`0` 行 `> 2` ULP）（来源平台：Ascend 950；证据等级：artifact_verified）。
- 单块即时释放非因果快速路径配合 `((tG > 1U) || (!isCausal))` 波次错峰将全 7 组形状的 `aiv_scalar` 占用从 **`17%` 降至 `13%`**，在 `16K×32K` 非因果全注意力上 `L2_min` 达 **`92.65%`**、4 轮 ABBA 净快 **`0.120 ms`**（来源平台：Ascend 950；证据等级：artifact_verified）。

## 失效边界

1. **何时才应考虑将 `L0C` 原子归约改道 AIV `UB`**：仅当 AIV `PIPE_MTE3` **不承担**高频 `CopyUbufToCbuf`（`UB -> L1`）跨核供给，且需要先在 `UB` 内完成 `Fixpipe` 不支持的非线性激活/复杂逐元素变换后再原子写回时，才评估 `L0C -> UB -> MTE3` 路径；只要处于 CV 双向流式耦合环路中，优先使用 `AIC PIPE_FIX` 原生 `L0C -> GM` 原子加。
2. **互质错位步距的工作区边界校验**：启用 `34,176` `float`（`+4.3%` 步距增量）前，必须在核内或 Host Tiling 严格校验 `candBytes <= maxDqWorkspaceBytes`；当外部宿主传入紧致最小工作区（无 `dK` 暂存区收缩富余）时，必须自动回退至紧凑 `32,768` `float` 步距，严禁越界踩踏相邻 `dBuf` 或 `dK` 缓冲区。
3. **已测配置 `~15,400` 字性能拐点与 `16,384` 字硬陷阱的区分**：离线反汇编门禁除检查 `< 16,384` 字（防 `507035` 崩溃）外，在本卡实测的 32 核融合 MXFP8 反向配置下突破 `~15,400` 字即出现明显 I-Cache 退化（建议将该类高频融合核的经验预算设为 `< 15,000` 字）；但性能退化拐点随具体算子的活跃 `VF` 工作集与循环结构而变，跨算子迁移时须结合 `msopprof` 实测重新标定。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`PIPE_FIX vs PIPE_MTE3 SetAtomicAdd bandwidth`、`Fixpipe L0C GM atomic port ceiling 115 GB/s`、`0x21600 34176 coprime L2 slice swizzle`、`SIMD_VF 15400 I-cache thrashing cliff`、`COL_TAIL_MODE template consolidation 14346`、`CopyUbufToCbuf MTE3 atomic serialization`

## 相关知识

- 关联候选卡 `cv_coupled_backward_s2_stationary_ub_to_l1_950`（Ascend 950 注意力反向：KV 驻留 L1 与 UB 直写消除中间工作区）：本卡中 `AIV PIPE_MTE3` 之所以不能被 `dQ` 原子写阻塞的上游根因（`PIPE_MTE3` 负责 `CopyUbufToCbuf` `UB -> L1` 双缓冲供给）。
- 关联候选卡 `507035_simd_vf_16k_inst_silent_text_omission_950`（Ascend 950 SIMD_VF 超 16K 指令静默丢段致 507035）：`16,384` 字（`64 KB`）编译静默丢段硬上限与离线 `llvm-objdump` 反汇编字数/栈帧审计方法；本卡进一步补齐 `< 15,400` 字的 `VF` I-Cache 性能退化悬崖与尾块模板合并手段。
- 关联候选卡 `507035_atomic_add_datacopypad_32b_mte3_barrier_wave_l2_950`（Ascend 950 原子写回：32B 对齐、MTE3 栅栏与 L2 错峰）：AIV `MTE3` 原子写的对齐/栅栏安全契约及 `WAVE_L2` 相位旋转基础。
- [Ascend 950 BSND 跨步 ND2NZ 扇区拐点与 GQA 波次门控](bsnd_direct_stride_nd2nz_512b_l2_sector_and_gqa_wave_gate_950.md)：`N_kv >= 8` `512 B` L2 扇区直读门控及因果 MHA 下 `tG > 1U` 门控基线，与本卡非因果 `((tG > 1U) || (!isCausal))` 扩展互补。
- 内置知识库参考（`[built-in]`）：`ops/ascendc/optimizations/p_p25_setatomicadd_datacopypad_hardware_atomic_write_i`（纯矢量算子内 `MTE3` 硬件原子写相对 SIMT `VEC` CAS 的优势，不含 CV 耦合下 `AIC PIPE_FIX` 与 `AIV PIPE_MTE3` 的端口带宽对比）与 `ops/ascendc/guides/matmul/fixpipe_ub_mirror_and_slot_reuse_contract`（`Fixpipe` 直达 `UB` 的槽位双向同步合同）。
- 关联候选卡 `rcms_modulo_schedule_pipev_synergy_and_q_stationary_crossover_950`（Ascend 950 模调度与 PIPE_V 超可加协同及 Q 驻留原子拐点）：在本卡 `KV` 驻留 `AIC PIPE_FIX` 原子上限基础上，给出保精度四项正交原语超可加联调与 `dQ` 原子税拆解。
- 关联候选卡 `q_stationary_l2_workspace_overflow_mte3_atomic_and_vf_mask32_950`（Ascend 950 Q 驻留四路原子瓶颈、VF 掩码压缩与 E4M3 饱和陷阱）：进一步证明即使在 `L2` 全驻留的小头数非因果形状下，`256 KiB L0C` 迫使 `Q` 驻留向外写出 `4` 块全局 `FP32` 原子加（对比 `KV` 驻留的 `2` 块），同样因本卡揭示的 `PIPE_MTE3` 原子吞吐墙与单槽 `ubGradBuf` 串行等待而净慢 `0.85 ~ 1.18 ms`。
