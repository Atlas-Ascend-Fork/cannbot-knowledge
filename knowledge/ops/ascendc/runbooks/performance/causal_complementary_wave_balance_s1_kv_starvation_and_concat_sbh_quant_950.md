---
type: Runbook
title: "Ascend 950 因果互补波次均衡、KV 饥饿 S1 路由与拼接双轴量化"
description: "基于 Ascend 950（dav-c310 / arch35）32 核同卡四路对照（多个 Qwen 形状与 WAN 32760 对照），给出多形状 MXFP8 FlashAttentionGrad（D=128，C++ 内核层 + Python/torch_npu SBH 打包层）三项泛化准则：核内波次互补配对消除 32 核模重数偏斜、KV 块饥饿或高分组比 GQA 切入单阶段 S1 Q-Stationary、以及 Host 侧拼接掩码路径选择。"
tags:
  - task.optimization
  - topic.performance.analysis
  - topic.implementation.tiling
  - topic.implementation.pipeline
  - topic.compute.quantization
  - topic.data_movement.layout_transform
status: draft
sources: []
created_at: "2026-11-28T00:40:00Z"
updated_at: "2026-12-10T03:51:00Z"
platforms:
  - "950"
aliases:
- concatenated npu_dynamic_mx_quant_with_dual_axis
---

# Ascend 950 因果互补波次均衡、KV 饥饿 S1 路由与拼接双轴量化

> **适用平台、版本与语言范围**：Ascend 950（`Ascend950DT_9582 32C exclusive card`，`dav-c310` / `arch35`，`32` AIC + `64` AIV，`1.50–1.65 GHz`）、CANN `9.3.0` 与 `9.2.0-B050`；模型/算子范围：MXFP8 `FlashAttention` / `FlashAttentionGrad`（`D = 128`）。第 一、二 节为 **C++ AscendC 设备内核层**（`src/fag/op_kernel/arch35/qfag_s2_stationary_mxfp8.h`、`src/fag/op_kernel/arch35/qfag_s1_stationary_mxfp8.h`）；第 三 节为 **Python / `torch_npu` Host 打包层**（`src/fag/host/qwen_sbh_packer.py`，仅适用于连续 `B == 1` `SBH [S, 1, N*128]`）。
>
> **来源说明（2026-11-28，脱敏源码与产物指纹）**：全部时延、32 核负载均衡比、`msprof` 管线利用率与 20 形状双参考数值校验数据均取自物理独占卡实测与非作者独立复核：工程提交 `mxfp8-fa-fag @ 18b3c894b0760e20f21aa3cc3647e811109bc237`（仅静态文本标识，非外部可访问链接）、性能报告 `R30_282F89311_BENCHMARK_REPORT.json`（`SHA-256: 0ddcd193f74c1978975bcde60ffda0ceb82c4d3877f7d22b721d507c3947fbc1`）、20 形状校验报告 `R30_20CASE_PRECISION_REPORT.json`（`SHA-256: c344c2d212d958ed0253db3b2c2439f88ea0a1ed2b8b12dbc95fadf7e8b3fa9d`）及独立复核报告 `r30_independent_verification_report.json`（`SHA-256: 64466f2dbb9ccde4acb92eddd5f305d4e28083740e41a74aa04da69e987258fc`）；本卡以 `draft` 收录。

## 适用场景

1. **短中序列因果注意力反向出现“MXFP8 纯核比 BF16 还慢”（如 `8K×8K` 或 `4K×4K` 因果块）**：长序列 `32K×32K` 因果加速正常（`1.48x–1.51x`），但切分到 `2K–8K` 本地因果块后反向吞吐骤降（父版在 `8K×8K` 因果仅 `0.84x` BF16，纯核 `2.26 ms`）。
2. **低 KV 头数 GQA 或短 `Skv` 形状在 `S2`（`KV-Stationary`）下出现 AIC 核心饥饿或单波次因果偏斜**：例如 `4K×4K, Nq:Nkv = 16:2` 因果（`tG = 8`），`256` 行 `K2` 外层切分仅产生 `32` 个任务（恰好 `1` 波次），无法跨波次配平下三角列长。
3. **Ring CP2 / 多形状 `B=1 SBH` 训练含打包总时间被 Host 转置与多次双轴量化启动吞噬**：纯核已领先 `BF16` / `HiF8`，但全局 `16K` CP2 含打包因前向 `15` 次 `BNSD <-> TND` 转置与反向 `4` 次独立 `npu_dynamic_mx_quant_with_dual_axis` 下发反落至 `0.86x` BF16。

## 一、因果波次互补配对均衡（`repeatPeriod = nK2 / gcd(nCores, nK2)`，C++ 内核层）

### 1. 短中因果块的模重数偏斜根因

在 `S2`（`K2 = 256` 外层驻留）因果反向中，第 `k2Idx` 个 `K2` 列块需执行的活跃 `Q2` 步数为 `nQ2 - k2Idx`（`k2Idx = 0` 最重、`k2Idx = nK2 - 1` 最轻）。当 `nK2` 与物理核数 `nCores = 32` 存在公因子时，朴素线性取模 `rawK2 = taskLinear % nK2` 会导致严重的**跨波次模重数锁步（Modulo Aliasing）**：
- 以 `8K×8K, B=1, N=16` 因果为例：`nK2 = 8192 / 256 = 32 == nCores`，共 `16 × 32 = 512` 个任务（`16` 个波次）。`aicIdx == 0` 在全部 `16` 个波次中**每次都抽到最重的 `k2Idx == 0`（`32` 步）**，而 `aicIdx == 31` 每次都抽到最轻的 `k2Idx == 31`（`1` 步），32 核最大/平均工作量偏斜高达 **`1.939x`**（最大/最小比 **`32.0x`**）！同理，`4K×4K`（`nK2 = 16`）偏斜 **`1.882x`**，`2K×2K`（`nK2 = 8`）偏斜 **`1.778x`**，`6144×6144`（`nK2 = 24`）偏斜 **`1.216x`**。

### 2. 周期预计算 + 互补列配对 + 纪元奇偶翻转双射

对任意 `(nCores, nK2)`，模相位每经过 **`repeatPeriod = nK2 / gcd(nCores, nK2)`** 个波次精确重复一次（为一个 `epoch`）。将同一头内的列索引重映射为首尾交错序列 `(0, nK2 - 1, 1, nK2 - 2, ...)` 后，任意相邻偶数/奇数槽 `(2p, 2p + 1)` 对应的活跃 `Q2` 步数之和恒等于常数 **`(nQ2 - p) + (nQ2 - nK2 + 1 + p) = 2 * nQ2 - nK2 + 1`**（槽 `2p` 列号为 `p`、槽 `2p + 1` 列号为 `nK2 - 1 - p`，各自步数按上文 `nQ2 - k2Idx`；**仅当方阵因果 `nQ2 == nK2` 时才退化为 `nK2 + 1`**）；再令相邻核对 `(2m, 2m + 1)` 按 `(epoch ^ wInEpoch) & 1U` 翻转奇偶槽归属，即可在不引入任何原子争用的前提下降低跨波次负载偏斜。

这里要把三个结论分开，不能从互补配对与奇偶翻转直接推出「对任意 `(nCores, nK2)` 精确配平」：
`repeatPeriod = nK2 / gcd(nCores, nK2)` 描述的是模相位周期；双射校验确认任务无遗漏、无重复；
**精确配平（`1.000000x`）只在下方「实测均衡与加速效果」枚举的形状上成立**。
已复现的反例：`nCores = 32`、`nQ2 = nK2 = 6`、`B*N = 16`（共 96 个任务、3 个满波、`nK2` 为偶数）时，
96 个 `(bn2, k2Idx)` 各派发一次、双射成立，但各核累计活跃 `Q2` 步数为 `7..14`、平均 `10.5`，
最大/平均 = **`1.333333x`**；该形状不在已验证清单内，下方实测数据不受影响。
判定一个新形状能否精确配平，只能按本节映射枚举各核的累计活跃 `Q2` 步数，不能由周期或双射推出：

```cpp
// C++ AscendC (qfag_s2_stationary_mxfp8.h): 零浮点开销欧几里得周期 + 因果互补双射
__aicore__ inline uint32_t S2ComputeWaveRepeatPeriod(const uint32_t nCores, const uint32_t nItems)
{
    uint32_t a = (nCores > 0U) ? nCores : 1U;
    uint32_t b = (nItems > 0U) ? nItems : 1U;
    while (b != 0U) { const uint32_t t = a % b; a = b; b = t; }
    const uint32_t period = (nItems > 0U) ? (nItems / a) : 1U;
    return (period > 0U) ? period : 1U;
}

__aicore__ inline uint32_t S2MapComplementaryCausalBlock(
    const uint32_t r, const uint32_t nItems, const uint32_t bn)
{
    if (nItems <= 1U) { return 0U; }
    if ((nItems & 1U) == 0U) { // 偶数 nK2：(0, nK2-1, 1, nK2-2, ...)，每对恒为 2*nQ2 - nK2 + 1 步（nQ2==nK2 时即 nK2+1）
        return ((r & 1U) == 0U) ? (r >> 1U) : (nItems - 1U - (r >> 1U));
    }
    const uint32_t rRot = (r + bn) % nItems; // 奇数 nK2：按 bn 轮转未配对中位块 nItems >> 1
    if (rRot + 1U == nItems) { return nItems >> 1U; }
    return ((rRot & 1U) == 0U) ? (rRot >> 1U) : (nItems - 1U - (rRot >> 1U));
}

// 主循环派发（保留已认证 32Kx32K MHA16 原路径逐位不变）：
const uint32_t w = taskLinear / nCores;
const uint32_t epoch = w / k2RepeatPeriod;
const uint32_t wInEpoch = w - epoch * k2RepeatPeriod;
const uint32_t candCore = aicIdx ^ ((epoch ^ wInEpoch) & 1U);
const uint32_t pairedCore = ((candCore < nCores) && ((w * nCores + candCore) < totalK2Tasks))
    ? candCore : aicIdx;
const uint32_t slot = w * nCores + pairedCore;
bn2 = slot / nK2;
k2Idx = S2MapComplementaryCausalBlock(slot % nK2, nK2, bn2);
```

- **实测均衡与加速效果**：遍历 `nK2 in 1..512, bn in 0..64` 共 `33,280/33,280` 项双射校验全部通过；在 `B*N2 = 16` 的 `2K / 4K / 6144 / 8K / 16K / 32K` 因果形状上 32 核活跃象限负载均衡比全部收敛至精确 **`1.000000x`**。`8K×8K` 因果 MHA16 纯反向核耗时由 **`2.26 ms` 降至 `1.28 ms`（提速 `1.77x`，反超 `BF16` 达 `1.49x`、`HiF8` `1.36x`）**，`4K×4K` 因果反向由 `0.85x` BF16 跃升至 **`1.37x` BF16**，`6144×6144` 因果纯核亦较父版提速 **`1.15x`**。

## 二、`KV` 饥饿与高分组比 GQA 的 `S1`（`Q-Stationary`）确定性分轴路由（C++ 内核层）

关联卡片[Q 驻留四路原子瓶颈](q_stationary_l2_workspace_overflow_mte3_atomic_and_vf_mask32_950.md)与[模调度与 PIPE_V 超可加协同](rcms_modulo_schedule_pipev_synergy_and_q_stationary_crossover_950.md)证明了在 **32 核饱和的多波次形状**（如 `WAN 32760` `totalK2Tasks = 640 = 20` 波次）上，`256 KiB L0C` 使 `S2`（`2` 块/步全局原子）严格快于 `S1`（`4` 块/步全局原子）。但当外层 `K2` 任务数不足以铺满 32 核或因果波次数 `< 2` 时，**核心空闲与单波次长短列失衡的代价远超 `dK/dV` L2 原子开销**：

| 形状与工况（独占 32C 物理卡） | `totalK2Tasks` (`S2`) | `totalQ2Tasks` (`S1`) | 最优分轴体制 | 纯反向耗时对比 | 物理主导因素 |
|---|---:|---:|---|---|---|
| **`WAN 32760×32760, 5:5` 无掩码** | `640` (`20.0` 波) | `640` (`20.0` 波) | **`S2` (`KV-Stationary`)** | **`11.00 ms`** vs `S1` `11.95 ms` | 32 核满载，`2 vs 4` 全局原子写占优 |
| **`4K×4K, GQA 16:2` 因果（`tG=8`）** | **`32` (`1.0` 波)** | **`256` (`8.0` 波)** | **`S1` (`Q-Stationary`)** | **`0.423 ms`** vs 父版 `S2` `0.621 ms` (**`1.47x`**) | `S2` 仅 1 波无法跨波配平；`S1` 8 波满载且零 `dQ` 原子 |

**确定性 `IsAdmittedCleanS1` 准入判据（`qfag_s1_stationary_mxfp8.h`）**：
1. **三类结构性 `KV` 饥饿不等式（满足其一且通过工作区容量校验 `wsNeededS1 <= wsGuaranteed` 即切入 `S1`）**：
   - 非因果 `K2` 核饥饿：`!causal && (totalK2Tasks < nBlocks) && (totalQ2Tasks > totalK2Tasks)`；
   - 因果少于 `2` 波次：`causal && (totalK2Tasks < 2 * nBlocks) && (totalQ2Tasks >= 2 * totalK2Tasks)`；
   - 高分组比小 `KV` GQA：`(tG >= 4) && (totalK2Tasks <= 2 * nBlocks) && (totalQ2Tasks >= 4 * totalK2Tasks)`。
2. **零 `SIMD_VF` 膨胀与数值不变量复用**：`S1` 将 `l0cDq0 + l0cDq1` 常驻 `L0C`（**`0` `dQ` 工作区、`0` `dQ` 原子加**，波末直接写出确定性 `BF16 dQ`），对 `dkAccGlobal / dvAccGlobal` 采用互质步距 **`0x21600 B`（`34,176` float = `267 × 512 B`）** + 相位错峰内层循环归约，并通过单个 `noinline` AIV 包装器直接复用 `QfagCleanS2Mxfp8::S2RunSingleTileVfR8`（**`+0` 额外 `__simd_vf__` 指令字**，完整保留 `P_scale = 256` 与 `4× Mins(x, 448.0f)`，总 `SIMD_VF = 11,146 << 16,384` 字）。原生支持任意 `Nq % Nkv == 0` GQA，无需像同期 `HiF8` 那样受 `N1 == N2` 限制做显式 `repeat_interleave`。

## 三、`SBH <-> TND` 零拷贝前向视图与 `[Q, dO, K, V]` 拼接双轴反向打包（Python Host 层）

在 `B == 1` 连续 `SBH [S, 1, N*128]` 训练链路（`src/fag/host/qwen_sbh_packer.py`）上，同步消除多形状 Host 下发与转置瓶颈：

1. **前向零转置 `SBH -> TND` 两次量化（消除全部 `15` 次全张量转置）**：利用 `SBH [S, 1, N*128]` 与 `TND [S, N, 128]` 的物理内存恒等性，将 `Q.view(Sq*Nq, 128)` 与 `K.view(Skv*Nkv, 128)` 沿行拼接为单次 `mx_quant(..., axis=-1)`，将 `V.view(Skv, Nkv*128)` 补齐 `64` 行后执行单次 `mx_quant(..., axis=0)`，输出 `out_tnd.view(Sq, 1, Nq*128)` 直接返回 `SBH`。
2. **反向 `[Q, dO, K, V]` 单次拼接二维双轴量化（`4 -> 1` 次 NPU 启动）**：当 `N_q == N_kv` 时，将 `64` 行对齐后的 `(q2, do2, k2, v2)` 沿 `dim=0` 拼成单张 `[2*Sq_pad + 2*Skv_pad, N*128]` 张量，**仅调用 `1` 次 `npu_dynamic_mx_quant_with_dual_axis`**（当 `N_q != N_kv` GQA 时因列宽不同拆为 `cat(q2, do2)` 与 `cat(k2, v2)` 共 **`2` 次调用**），并在 `Sq == Sq_pad` 时将 `q_t` 与 `do_t` 合并为单次 `view(2, Sq, N, 128).transpose(1, 2).contiguous()`：

```python
# Python / torch_npu (src/fag/host/qwen_sbh_packer.py, 仅限 B==1 连续 SBH 且 head_dim==128):
if nq == nkv:
    cat_all = torch.cat((q2, do2, k2, v2), dim=0)  # [2*sq_pad + 2*skv_pad, nq*128]
    yd, sd, ys, ss = dual_quant(
        cat_all, round_mode="rint", dst_type=torch.float8_e4m3fn, scale_alg=1
    )
    # 按行切片零拷贝还原 q, dout, k, v_t 与四路 E8M0 尺度，16 项操作数与逐张量量化 100% 逐字节一致
```

- **端到端含打包反转效果**：全局 `16K` CP2（`8K×8K` 因果 + `8K×4K / 4K×8K` 跨 rank 块）前反向含打包总时间由父版 **`6.187 ms`（`0.86x` 落后 `BF16` `5.294 ms`）大幅压降至 `4.750 ms`（`1.11x` 反超 `BF16`，并击败 `HiF8` `5.175 ms` 夺得第一）**；全局 `8K / 16K / 32K / 64K` 纯核总时间四档全拿第一（相对 `BF16` 为 **`1.36x, 1.50x, 1.51x, 1.50x`**），`16K / 32K / 64K` 含打包总时间三档全拿第一（**`1.11x, 1.35x, 1.33x`**）。

## 验证信号

- **同卡四路性能与管线核验（`Ascend950DT_9582 32C exclusive card`）**：覆盖全局 `8K/16K/32K/64K` CP2（`96/96` 格）与单块 `16/16` 矩阵及守卫形状（零 `未测`）；`msprof` 确认 `4K/8K/16K/32K` 因果反向 `aic_mac_ratio` 达 `60.2% -> 71.9% -> 79.3% -> 83.4%`；CANN 9.3.0 编译产物（`21cc29d4...`）`SIMD_VF = 11,146` 字、`vf_r232 = 0 B`、真实寄存器溢出为 `0`（来源平台：Ascend 950；证据等级：artifact_verified）。
- **20 形状双模式独立数值门禁（`160/160 PASS`）**：对比跨架构逐位一致的 `PCG64` 输入、分块 `IEEE-754 float64` 参考与 `GB10` MXFP8 标杆，`tools/frozen_metrics.py` 自串联 Mode 1（`100/100`）与共享保存态 Mode 2（`60/60`）合计 **`160/160 PASS`**，非有限元素为 **`0`**，`float64` 余弦位于 `[0.9974709, 0.99999993]`，且在已认证 `32K` 因果 MHA16 与 `WAN 32760` 无掩码上 `dK/dV` 与父版 `SHA-256` **100% 逐位一致**（来源平台：Ascend 950；证据等级：artifact_verified）。

## 失效边界

1. **短序列含打包的固定量化启动开销边界（未开启 `BSN2` 零转置时为单块 `>= 8K×8K`，开启 `BSN2` 后下探至 `4K×4K` 无掩码与 `6144×6144` 因果）**：仅采用前向零转置与反向单次拼接双轴量化但保留 `4` 次反向 `Transpose` 时，全局 `8K` CP2 含打包为 `2.154 ms`（`0.72x` BF16），单块拐点为 `>= 8K×8K`；配合关联卡片 `0x42534E32` 五张量零转置直读将反向 `Transpose` 清零后，全局 `8K / 16K` CP2 含打包进一步压降至 `1.824 / 4.433 ms`（`16K` 反向 `3.124 ms` 反超 `HiF8` `3.251 ms`），单块 `4K×4K` 无掩码（`1.06x`）与 `6144×6144` 因果（`1.07x`）亦反超 `BF16`，在 Python `ConcatD` 层仅剩 `2K×2K` 单块与全局 `8K` CP2（`0.85x` BF16）受限于拼接启动底噪（切入 C++ 单 `OpCommand` + `64` 行整除零 D2D 拷贝量化后，全局 `8K` CP2 进一步降至 `1.554 ms` 达 `1.00x` BF16）。
2. **`MapComplementaryCausalBlock` 的奇偶 `nK2` 与 `< 2` 波次边界**：当 `nK2` 为偶数时 `(k, nK2 - 1 - k)` 严格等工作量配对；当 `nK2` 为奇数时中间块 `nK2 >> 1` 无互补伙伴，需靠 `(r + bn) % nK2` 在不同头间轮转均摊；若 `S2` 总波次数 `< 2`（例如 `B*N2 = 16, S = 512, nK2 = 2` 仅 `32` 个总任务 = `1` 波次），跨波次核翻转无法在同一核内配平长短列，应满足第 二 节不等式时转入 `S1`。**偶数 `nK2` 且总波次数为奇数时同样配不平**：`(epoch ^ wInEpoch) & 1U` 是把相邻两波配对，奇数波必有一波落单。在 `nCores = 32`、`B*N2 = 16` 上实测，`nK2 = 6`（3 波）为 `1.333333x`、`nK2 = 10`（5 波）为 `1.236364x`，而 `nK2 = 4/8/12/16/24/32/48/64/96/128`（偶数波）均为 `1.000000x`。跨 `nCores in {16, 32, 64}`、`B*N2 in {1, 2, 4, 8, 16, 32}`、`nK2 in 1..64` 共 377 组的枚举显示，「偶数波即精确配平」并非普适（例如 `nCores = 16, B*N2 = 1, nK2 = 32` 为 2 波却是 `1.242424x`），充要条件尚未刻画；**新形状必须按本卡映射枚举各核累计活跃 `Q2` 步数后才能断言配平**。
3. **32 核已饱和形状（`totalK2Tasks >= 2 * nCores` 且非高分组小 `KV`）严禁切入 `S1`**：一旦 `S2` 拥有充足波次（如 `16K/32K` MHA 或 `WAN 32760` `20` 波次），`S1` 的 `4` 块全局原子写回必慢于 `S2`（`+0.83 ~ +1.16 ms`），且切入 `S1` 前必须核验 `wsNeededS1 <= wsGuaranteed` 防工作区越界。
4. **Python 拼接打包形状约束与 C++ `Mins(448.0f)` / `P_scale=256` 硬红线**：单次 `[Q, dO, K, V]` 拼接仅在 Python `B == 1` 连续 `SBH`、`head_dim = 128`、尾行确定性补 `0` 至 `64` 倍数且 `N_q == N_kv` 时有效（`N_q != N_kv` 必须分 `[Q, dO]` 与 `[K, V]` 两次量化；`B > 1` 严禁做 `SBH <-> BSND/TND` `.view()`）；C++ 侧 `S1` 与 `S2` 均严禁移除 `P_scale = 256` 及 `Cast<fp8_e4m3fn_t>` 前的 `4× Mins(x, 448.0f)` 防 `0x7F NaN` 钳位。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`8K causal slower than BF16`、`causal wave modulo aliasing 1.94x`、`gcd(nCores, nK2) repeatPeriod`、`MapComplementaryCausalBlock complementary-pair causal wave balancing`、`GQA short sequence AIC core starvation`、`KV starvation S1 Q-Stationary routing activeKPs nCores`、`SBH to TND zero-copy view 15 transposes Global 16K CP2 With-Packing`

## 相关知识

- [Ascend 950 BSN2 五张量零转置直读与 LoadDataToL0BMx 对角块步距修正](bsn2_zero_transpose_kt_loadl0bmx_srcstride16_and_s1_s2_direct_read_950.md)：在本卡拼接双轴量化基础上将反向残余 `4` 次 `Transpose` 彻底归零（`0x42534E32` 覆盖 `k_t + k_descale_t` 与 `S2/S1`）；漏看会在中短块白付 `0.15~0.22 ms` 转置税。
- [Ascend 950 模调度与 PIPE_V 超可加协同及 Q 驻留原子拐点](rcms_modulo_schedule_pipev_synergy_and_q_stationary_crossover_950.md)：给出 32 核饱和多波次下 `S2` 优于 `S1` 的全局原子写拐点与强制 `4× Mins(x, 448.0f)` 饱和红线；漏看易在长序列满波次形状误开 `S1` 引发 `+0.83~1.16 ms` 退化或 `dV NaN`。
- [Ascend 950 C++ 单 OpCommand 零 D2D 拷贝量化、按流暂存池与 Ring 驻留切片复用](cpp_opcommand_zero_d2d_mx_quant_stream_scratch_arena_and_ring_qpre_950.md)：在 `64` 行整除形状上用 C++ 单 `OpCommand` 原位零 D2D 拷贝与按流暂存池替代本卡第 三 节 Python `torch.cat`，清零 `ConcatD` 与 `MEMCPY_ASYNC`；漏看会在 `32K` 额外产生 `1.02 GiB` HBM 暂存读写与 `recordStream` 抖动。
