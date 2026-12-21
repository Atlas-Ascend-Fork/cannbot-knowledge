---
type: Optimization
title: "DAV_3510 (Ascend 950) MIX_AIC_1_2 Fixpipe ROW_MAJOR dualDstCtl=1 (L0C→UB→AIV) 卸载：零额外 HBM 往返的逐比特精确后处理与实测消融"
description: "Ascend 950DT (DAV_3510, CANN 9.2.3) AscendC C++ 矩阵算子需完整 23-bit FP32 标量缩放与 CAST_RINT 精确后处理（如 MLA Backward dQ/dK * scale）时，用 MIX_AIC_1_2 + Fixpipe dualDstCtl=1 把 L0C FP32 直送双 AIV UB 完成 Muls+Cast 与连续 BF16 写出，取代仅保留 10-bit 尾数的随路量化和引入 GB 级 HBM 往返的独立 cast kernel。"
tags:
  - task.optimization
  - topic.data_movement.data_copy
  - topic.implementation.pipeline
  - topic.precision
  - topic.programming_model.execution_unit.cube
status: draft
sources: []
created_at: '2026-12-01T01:52:00Z'
updated_at: '2026-12-10T03:51:00Z'
platforms:
  - '950'
---

# DAV_3510 (Ascend 950) `MIX_AIC_1_2` `Fixpipe ROW_MAJOR dualDstCtl=1` (`L0C → UB → AIV`) 卸载：零额外 HBM 往返的逐比特精确后处理与实测消融

> **来源说明（2026-12-01）**：本卡基于 `Ascend950DT_9582`（`DAV_3510`）、CANN `9.2.3` 单卡锁频独占实测（F21 8K 非因果 MLA Backward `base_bb208805`、`V9`、`V10`、`V10b`、`V10c` 受控消融，归档提交 `8f5235fed2835c7acef2f00ecd8b290525d5219a`）与离线 `inspect-elf` 审计整理；文中全部收益结论严格限定在已测 F21 消融范围内，未采集 `V9` vs `V10c` 硬件 PMU 细项，按治理规范以 `draft` 收录。

## 背景与问题

在 Ascend 950DT（`DAV_3510`，CANN `9.2.3`）上优化 BF16 输入输出、FP32 `L0C` 累加的矩阵/注意力反向算子（以 Asymmetric MLA Backward `B=1, H=32, S=8192, Dq=192, Dv=128` 为实测样本）时，输出梯度 `dQ`、`dK` 需要在 FP32 累加完成后乘以标量 `scale` 再按 `RoundMode::CAST_RINT` 转 BF16 写出。三条常见路径各有明显短板：

1. **传统 4-kernel FP32 中间落盘 + 独立 `cast` kernel（`base_bb208805`）**：逐比特精确，但额外产生 `>1.02 GB` FP32 读写与独立 launch 开销（`r21_cast_leaves` 独占 `546.22 µs`）。
2. **上游预乘 `dS * scale` + Cube 直接 `Fixpipe F322BF16` 到 GM（`V9`）**：消除 FP32 落盘达到 `92.443% MFU`（`8,947.95 µs`），但因缩放提前到 BF16 截断前，输出与 FP32-cast 基线仅 `1/3` 叶子逐比特一致（`dV` 一致，`dQ`/`dK` 存在 1-ULP 级差异）。
3. **硬件 Fixpipe 随路标量量化 `QF322BF16_PRE`**：按 CANN `DAV_3510` 规范（`accompanying_quantization.md` 表 2），Fixpipe 随路标量系数采用 `(1, 8, 10)` 格式（截断 FP32 低 13 bit 尾数），**无法**与完整 23-bit 尾数的 AIV FP32 `Muls` 逐比特等价。

## 核心机制

利用 `DAV_3510` `KERNEL_TYPE_MIX_AIC_1_2` 硬件直连通路 **`Fixpipe<float, float, {CO2Layout::ROW_MAJOR, true}>` + `dualDstCtl = 1`**，把 `L0C` 中的 `M × N` FP32 累加结果按 M 维对半切分为两个 `(M/2) × N` **行主序（ND）**块，零 GM 落盘直送同 AI Core 内两颗 AIV 各自的 UB：

```cpp
constexpr FixpipeConfig SplitRowsRowMajor = {CO2Layout::ROW_MAJOR, true};

__aicore__ inline void MoveTileRowMajorToUb(LocalTensor<float> dstUb, LocalTensor<float> srcL0C,
                                            uint16_t mSize, uint16_t nSize) {
    FixpipeParamsArch3510<CO2Layout::ROW_MAJOR> params{};
    params.mSize = mSize;         // 如 128 -> AIV0 收 rows [0..63], AIV1 收 rows [64..127]
    params.nSize = nSize;         // 如 192 (16 的倍数, nSize*4 字节为 32B 倍数)
    params.srcStride = mSize;     // L0C NZ 源跨度 (C0_Size 单位)
    params.dstStride = nSize;     // Arch3510 下单位为 element
    params.dualDstCtl = 1;        // 按 M 维一分为二直送 SUB_BLOCK 0/1 UB
    params.quantPre = QuantMode_t::NoQuant;
    params.unitFlag = 0;
    Fixpipe<float, float, SplitRowsRowMajor>(dstUb, srcL0C, params);
}
```

### 两种落地形态（均零额外 HBM 往返、非原子连续写回）

1. **纯 Cube 归约核升级为 `MIX_AIC_1_2`（空闲 AIV 承接非原子连续 BF16 尾声）**：
   - 将原本 `KERNEL_TYPE_AIC_ONLY` 的 `r21_reduce_dq` 改为 `KERNEL_TYPE_MIX_AIC_1_2`（32 AIC + 64 空闲 AIV，每 AIV 拥有 `248 KiB = 253,952 B` 可用 UB）。
   - UB 双槽账本：`2 × (64×192 FP32 = 49,152 B) + 2 × (64×192 BF16 = 24,576 B) = 147,456 B <= 253,952 B`。
   - AIC 每完成 `64` 步 `kt` 累加后，经 `Fixpipe L0C -> UB` 交棒给两颗空闲 AIV（`CrossCoreSetFlag<4, PIPE_FIX>`，flag `{3, 4}` / 归还 `{5, 6}`）随即进入下一组 `Mmad`；两颗 AIV 在下一组 `Mmad` 周期内并行完成 `Muls(f32, scale)` + `Cast(bf16, f32, CAST_RINT)` + 连续 `DataCopy` 写 GM。
   - **已测单点观测**：在 F21 消融中，`r21_reduce_dq` 实测分核耗时从 `V9`（`AIC_ONLY` 直接 `Fixpipe F322BF16 -> GM`）的 `1,978.31 µs` 降至 `V10/V10b/V10c` 的 **`1,955.30 / 1,955.20 / 1,954.95 / 1,955.00 µs`**（净降约 `23 µs`）并恢复 `dQ` 逐比特精确（注：该 `23 µs` 差值为实测壁钟对照结果；因本轮未采集 `V9` vs `V10c` 硬件 PMU 细项，不外推为普适硬件带宽定理）。

2. **高 UB 占用 `MIX_AIC_1_2` 核的分块摊销卸载（消除 tile 边界同步冒泡）**：
   - 当核内 AIV UB 已被主循环占用大半（`r21_shared_score` 主双缓冲 `UbBytes = 197,632 B`），按真实可用 UB 上限 **`ArchTag::UB_SIZE = 248 KiB = 253,952 B`** 仅剩 `56,320 B`：
     - 让 `dkUbF32`（`64×192 FP32 = 49,152 B`）与非同时存活的 `keyUb`（`24,576 B`）**复用同一段 UB 偏移**，并配 16 行输出块 `dkUbBf16`（`16×192 BF16 = 6,144 B`），总 UB `= 252,928 B <= 253,952 B`（净余 `1,024 B`）。
     - **受控消融验证的调度关键**：在 `V10` 中若于 `tile t` 末尾同步排空 `dK`，会阻塞 `tile t+1` 的 `qt=0` 使 `r21_shared_score` 上涨至 `6,965.58 µs`（较 `V9` 慢 `+135.5 µs`）；`V10b/V10c` 将 `dK(t)` 的 4 个 `16×192` 块**摊销到 `tile t+1` 的 `qt = 1, 2, 3, 4`** 迭代空隙内执行，再在 `qt = 8..10` 执行 `keyUb` 打包并置位 `DkUbFree`（flag `14`），实测将 `r21_shared_score` 拉回 **`6,827.91 / 6,825.25 / 6,823.76 µs`**（单因子净省 **`-137.7 µs`**）。

## 实测证据（Ascend 950DT, `Ascend950DT_9582` 单卡, CANN `9.2.3`, F21 8K MLA Backward）

同一物理卡、同一 W3R5 评测口径（`OPS = 3,573,412,790,272`，`432 TFLOPS`，原始 FP64 混合容差 `134,217,728` 元素全部 `matched_ratio=1.0`，`repeat3_exact=True`）：

| 版本 | 后处理与 `r21_delta` 变更变量 | W3R5 `hot_mean_us` | 物理 MFU | 分核耗时 (`delta / score / dq / cast`, `µs`) | 冻结基线 3 叶子逐比特 |
|---|---|---:|---:|---|---|
| `base_bb208805` | 4-kernel FP32 落盘 + `r21_cast_leaves` | `15,350.14` | `53.887%` | `469.63 / 11,274.34 / 3,059.95 / 546.22` | **`3/3`** (`0a5c505c…`) |
| `V9` (`cee8669a…`) | 预乘 `dS*scale` + `Fixpipe F322BF16 -> GM` | `8,947.95` | `92.443%` | `139.58 / 6,830.06 / 1,978.31 / 0` | `1/3` (`8b9b0eea…`) |
| `V10` (`10c1ad1d…`) | `L0C->UB->AIV`（tile 尾同步 `dK` + 128-Gather `delta`） | `9,322.92` | `88.725%` | `402.04 / 6,965.58 / 1,955.30 / 0` | **`3/3`** (`0a5c505c…`) |
| `V10b` (`4ff81373…`) | **`dK` 摊销到 `qt=1..4`**（`score -137.7 µs`）+ legacy `Add` `delta` | `9,098.37` | `90.915%` | `315.27 / 6,827.91 / 1,955.20 / 0` | **`3/3`** (`0a5c505c…`) |
| **`V10c` run1** (`363d186f…`) | **+ 3-VF 缓冲分离 `ExactArmReduction`**（`delta -171.7 µs`） | **`8,923.79`** | **`92.694%`** | **`143.60 / 6,825.25 / 1,954.95 / 0`** | **`3/3`** (`0a5c505c…`) |
| **`V10c` run2** (`363d186f…`) | 独立复现验证（`0.0087%` 抖动） | **`8,923.01`** | **`92.702%`** | **`144.25 / 6,823.76 / 1,955.00 / 0`** | **`3/3`** (`0a5c505c…`) |

- 离线 `inspect-elf` 与冷重建：`V10c` 双核 `.aicore.bin` 均 `0` register spills、`vf_r232 = 0 B`，零 NPU 冷重建 DSO 与双核 ELF 逐字节一致（`363d186f…`，归档提交 `8f5235fed2835c7acef2f00ecd8b290525d5219a`）（来源平台：Ascend 950；证据等级：artifact_verified）。

## 实测踩坑与反例

1. **`DAV_3510` 可用 UB 上限是 `248 KiB`（`253,952 B`）而非 `256 KiB`**：`V10` 初版按 `32×192` BF16 输出块申请 `259,072 B`，触发 `static_assert(TotalUbBytes <= ArchTag::UB_SIZE)` 编译失败；缩小为 `16×192`（`6,144 B`，4 块摊销）后落入 `252,928 B <= 253,952 B` 编译通过。
2. **同一 `__simd_vf__` 内 `StoreAlign` 后直接 `Load` 同 UB 地址触发 UB RAW 精度崩溃**：`V10c` 首版（`v10c_p5_run1`）在单 VF 内 `StoreAlign(rowPtr, v0)` 后直接 `Load(v1, rowPtr + 8)` 且无 `PipeBarrier<PIPE_V>()`，读到陈旧 UB 数据导致 `dQ matched_ratio = 0.149`；拆分为 3 个严格读写缓冲分离的 VF（`ExactArmFold32VF -> ExactArmFold8VF -> ExactArmLaneSum8VF`，间隔 `PipeBarrier<PIPE_V>()`）后立刻恢复 `3/3` 逐比特精确且 `r21_delta` 从 `315.27 µs` 降至 `143.60 / 144.25 µs`。
3. **`QF322BF16_PRE` 不可用于逐比特 FP32 `Muls` 替代**：随路标量系数仅 10-bit 尾数，仅适用于允许 `~1e-3` 缩放截断误差的场景。

## 失效边界

- **平台与架构边界**：`FixpipeParamsArch3510<CO2Layout::ROW_MAJOR>` + `dualDstCtl=1` 为 **Ascend 950（`DAV_3510`）专属**且仅适用于 `MIX_AIC_1_2`（1 AIC : 2 AIV）；`A2`/`A3`（`DAV_2201`）无 `L0C -> UB` 直通通路，不可迁移。
- **与高负载 AIV `PIPE_MTE3` 原子归约的严格区分**：本卡收益建立在 **非原子连续 BF16 写出** 且 **AIV `PIPE_MTE3` 存在空闲窗口**（如升级 `AIC_ONLY` 核或在 `qt=1..4` 错峰）之上；若核内 AIV `PIPE_MTE3` 已高负载承担 `CopyUbufToCbuf`（`UB -> L1`）跨核供给且目标写出为 **FP32 `SetAtomicAdd`**，卸载到 AIV `PIPE_MTE3` 反而会因原子端口吞吐墙与队头阻塞显著变慢（见相关卡 `fixpipe_vs_mte3_atomic_ceiling_coprime_l2_swizzle_and_vf_icache_cliff_950`）。
- **几何与对齐边界**：`dualDstCtl=1` 按 M 维切分要求 `mSize` 为偶数（推荐 `16` 的倍数），`nSize` 为 `16` 的倍数且 `nSize * sizeof(float)` 为 `32 B` 的倍数，UB 目标地址 `32 B` 对齐（依 [`FixpipeL0CToUB`](../apis/simd_api/basic_api/cube_compute_isasi/cube_compute_store/fixpipe_l0_c_to_ub.md) 的 `dst` 契约；源 `L0C` 侧为 `64 B`）；启用 `dualDstCtl=1` 时 `quantPre` 须为 `NoQuant`。
- **UB 容量与单点外推边界**：若单半块 `(M/2) × N × 4B` 及窄化缓冲超过 `248 KiB`（如 `Dq > 192` 且主循环已占高 UB），须改切 N 维分批 `Fixpipe`；本文数值仅在 F21 8K 非因果 MLA Backward（`B=1, H=32, S=8192, Dq=192, Dv=128`，CANN `9.2.3`）实测，其他 shape、因果掩码或不同 AIC/AIV 算力比算子迁移时须独立复测 UB 账本与 W3R5 收益。

## 相关卡片

- [Fixpipe（L0C Buffer 到 UB 数据搬运）](../apis/simd_api/basic_api/cube_compute_isasi/cube_compute_store/fixpipe_l0_c_to_ub.md) —— 权威 API 契约（给出 `FixpipeParamsArch3510` 字段与 `dstStride` 以 element 计的规则）；本卡补充 `248 KiB` 可用 UB 账本、非原子尾声实测消融与 `qt=1..4` 分块摊销调度。
- [Ascend 950 Fixpipe 原子上限、互质错位与 VF 缓存悬崖](../runbooks/performance/fixpipe_vs_mte3_atomic_ceiling_coprime_l2_swizzle_and_vf_icache_cliff_950.md) —— 与本卡形成严格边界对照：该卡证明在 `CopyUbufToCbuf` 繁忙的 AIV `PIPE_MTE3` 上卸载 **FP32 原子写** 必慢（`+0.60 ms`），本卡证明在空闲/错峰 AIV 上卸载 **非原子连续 BF16 精确后处理** 可同时实现零额外 HBM、`3/3` 逐比特精确与 F21 实测提速。
- [DAV_3510 (Ascend 950) 手写同步保留区：TPipe 预置 M_MTE1 {0..2} 致 507015 L0A ECC 与 MIX_AIC_1_2 CrossCore mode=4 {#1, #15} / SyncAll 冲突挂死](../runbooks/runtime/dav3510_tpipe_mmte1_crosscore_sync_reservations.md) —— 落地本卡 `MIX_AIC_1_2` `L0C -> UB` 跨核交棒时必须遵守的 `flagId` 安全区间（如 `r21_reduce_dq` 用 `{3..6}`、`r21_shared_score` 用 `{13, 14}` 避开 `{1, 15}`），漏掉会直接触发挂死。
