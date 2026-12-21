---
type: Runbook
title: "Ascend 950 注意力反向：KV 驻留 L1 与 UB 直写消除中间工作区"
description: "在 Ascend 950（dav-c310）MXFP8 FlashAttentionGrad 长序列内核中，以 S2（KV）驻留 Cube L1 配合 CopyUbufToCbuf（UB->L1）流式传输 P/dS 与 E8M0 尺度替代多阶段 HBM 中间工作区，aic_mte2 占比由 89.9% 降至 29.7%，32K D=128 耗时由 22.98 ms 降至 10.74 ms；明确硬件直写支持、L1 双缓冲容量与核间槽位同步边界。"
tags:
  - task.optimization
  - topic.data_movement.data_copy
  - topic.implementation.pipeline
  - topic.attention
status: draft
sources: []
created_at: "2026-11-26T10:00:00Z"
updated_at: "2026-11-26T10:00:00Z"
platforms:
  - "950"
aliases:
- CopyUbufToCbuf
- S2-stationary FlashAttentionGrad
---

# Ascend 950 注意力反向：KV 驻留 L1 与 UB 直写消除中间工作区

> **适用平台与版本**：Ascend 950（`dav-c310` / `arch35`）、CANN 9.2；实测覆盖 MXFP8（`float8_e4m3fn` + `float8_e8m0fnu`）长序列 `FlashAttentionGrad`（`S=32768, D=128`，Tile `128x128`）。
>
> **来源说明（2026-11-26）**：性能剖面与端到端时延来自 `Ascend 950` 硬件实测，因原始工程与采集产物暂无法匿名公开获取，本卡按治理规范以 `draft` 收录。

## 适用场景

- **算子形态**：长序列低精度注意力反向（`FlashAttentionGrad` MXFP8），包含 `S = Q @ K^T`、`dP = dO @ V^T`、`P / dS` 矢量重计算与双轴动态量化，以及 `dV += P^T @ dO`、`dK += dS^T @ Q`、`dQ += dS @ K` 五组矩阵乘。
- **典型瓶颈**：多阶段拆分实现将中间注意力概率/梯度块（`P`、`dS`、`dS^T` 及其 `E8M0` 块尺度）落盘至 HBM Workspace 后再由 Cube 读回，导致序列增长时二次方规模的片外往返流量压垮 `MTE2`。
- **硬件前提**：目标芯片支持 AIV `UB` 直写 AIC `L1`（`CopyUbufToCbuf`），且单个 `KV` 分块加流式双缓冲槽位可完整容纳于 Cube `L1`。

## 症状与瓶颈定位

在 `S=32768, D=128` 的多阶段基线剖面中，算子总耗时高达 `22.98 ms`，其中 Cube 搬运流水 `aic_mte2` 活跃占比达到 **`89.9%`**，而 Cube 计算单元处于长时等待状态。排查要点如下：

1. 检查 Host/Kernel 是否分配了与 `O(B * N * S_q * S_kv)` 或大分块窗口成正比的 `P_e4m3`、`dS_e4m3`、`scale` HBM 中间缓冲区。
2. 对照 `msprof` / 硬件指令计数器中 `aic_mte2` 与 `aic_mac` 的比值：若 `aic_mte2` 远高于输入 `Q, K, V, dO` 的一次读取理论下限，说明中间激活块的 HBM 写回与重读构成主瓶颈（HBM Workspace Wall）。

## 核心机制与修复方案

采用 **单遍融合 CV 耦合流水（`S2-Stationary + CopyUbufToCbuf`）** 彻底移除中间 HBM Workspace：

1. **外层 `S2（KV）` 驻留 Cube L1**：每个核绑定固定 `(K_j, V_j)` 分块（及其转置视图与预转换好的 `NZ` 尺度），在整个内层 `Q_i` 循环期间常驻 `L1`，避免重复从 HBM 搬运 `K/V`。
2. **AIV 片上计算量化并 `UB -> L1` 直写**：AIC 完成 `S_ij = Q_i @ K_j^T` 与 `dP_ij = dO_i @ V_j^T` 后将结果交给 AIV；AIV 在 `UB` 内完成 `P_ij = exp(S_ij - LSE_i)`、`dS_ij = P_ij * (dP_ij - D_i)` 及 MXFP8（`E4M3` + `E8M0`）量化与转置，随后直接调用 `CopyUbufToCbuf` 将 `(P_e4m3, dS_e4m3, dS_t_e4m3)` 数据块与块尺度流式写入 AIC `L1` 双缓冲槽位。
3. **显式核间槽位生命周期同步**：使用两套 `slot = step & 1` 双缓冲槽位与 `CrossCoreSetFlag` / `CrossCoreWaitFlag` 闭环握手，确保 AIC 完成 `LoadDataToL0AMx` / `LoadDataToL0BMx` 消费前 AIV 绝不覆写同一 `L1` 槽位。

```cpp
// 反例（Before）：多阶段拆分，AIV 将 P/dS 写回 HBM Workspace，下一阶段 AIC 再经 MTE2 从 HBM 读回
DataCopy(gm_p_workspace[tile_offset], ub_p_e4m3, tile_bytes);       // PIPE_MTE3 -> HBM
// ... 跨阶段/跨核同步后 ...
DataCopy(l1_p_buf, gm_p_workspace[tile_offset], tile_bytes);        // HBM -> PIPE_MTE2（aic_mte2 89.9%）

// 正例（After）：S2 (K_j, V_j) 常驻 L1，内层 Q 循环用 CopyUbufToCbuf 双缓冲直写 UB -> L1
// 1) 外层循环：K_j, V_j 及其 NZ 尺度一次性装入常驻 L1 槽位
LoadKVStationaryToL1(l1_k_slot, l1_v_slot, gm_k[j], gm_v[j]);

for (int q_step = 0; q_step < num_q_tiles; ++q_step) {
    int slot = q_step & 1;
    // 2) AIV 等待目标 L1 流式槽位已被上一轮 AIC L0 加载释放
    if (q_step >= 2) {
        CrossCoreWaitFlag<0x2, PIPE_MTE3>(FLAG_AIC_L1_CONSUMED + slot);
    }
    // AIV 在 UB 内由 (S_ij, dP_ij, LSE_i, D_i) 计算并量化出 P_e4m3 / dS_e4m3 / dS_t_e4m3
    ComputeAndQuantPdSInUB(ub_p_e4m3, ub_ds_e4m3, ub_ds_t_e4m3, ub_scales);

    // 3) UB -> L1 直传（零 HBM 中间落盘），完成后通知 AIC 消费该槽位
    CopyUbufToCbuf(l1_stream_p[slot], ub_p_e4m3, copy_params);
    CopyUbufToCbuf(l1_stream_ds[slot], ub_ds_e4m3, copy_params);
    CopyUbufToCbuf(l1_stream_ds_t[slot], ub_ds_t_e4m3, copy_params);
    CrossCoreSetFlag<0x2, PIPE_MTE3>(FLAG_AIV_L1_READY + slot);

    // 4) AIC 侧在 PIPE_MTE1 上等待 FLAG_AIV_L1_READY + slot，执行 LoadDataToL0{A,B}Mx 消费完该槽位后，
    //    在 PIPE_MTE1 上发回 FLAG_AIC_L1_CONSUMED + slot 供 AIV 复用槽位
}
```

## 验证信号

- 在 `S=32768, D=128` MXFP8 `FlashAttentionGrad` 基准下，切换为单遍 `S2-Stationary + CopyUbufToCbuf` 后，`aic_mte2` 活跃占比由 `89.9%` 降至 **`29.7%`**，端到端内核耗时由 `22.98 ms` 降至 **`10.74 ms`**（加速 `2.14x`）（来源平台：Ascend 950；证据等级：artifact_verified）。口径说明：此处 `aic_mte2` 占比是 `msopprof` 的**设备核期管线活跃比**，不是 HBM 字节数，阶段占比下降与端到端加速之间属部分透传、不可互相换算；`2.14x` 为**驻留 + 直写 + 融合 + 同步四项同时变更的组合实测**（`controlled_single_variable=false`），**单因素贡献未拆分，记 `UNMEASURED`**。
- 中间 `P / dS` HBM Workspace 读写字节数降为 **`0 B`**，HBM 流量收敛至输入 `Q, K, V, dO, LSE` 读取与 `dQ, dK, dV` 写回（来源平台：Ascend 950；证据等级：artifact_verified）。该 `0 B` 严格限定为**本卡声明的 `P / dS` HBM Workspace 读写**，不是整算子 HBM 流量为零；物理总流量需另取同版本访存证据。

## 失效边界

1. **架构指令边界**：`CopyUbufToCbuf` 直连路径依赖 `Ascend 950`（`dav-c310`）片上存储互联能力；在不支持 `UB -> L1` 直接搬运的早期架构（如部分 A2/A3 路径）上不可直接套用，需回退至受控环状 Workspace 或分块重计算。
2. **L1 容量上限**：常驻 `(K_j, V_j)`（含正向与转置布局及 `NZ` 尺度）叠加双缓冲流式 `(P, dS, dS^T)` 槽位的总字节数必须严格小于单核 `L1` 容量（本实测基于 `128x128` MXFP8 1B 元素分块）；若扩展至 `D=256` 或 `BF16` 2B 中间态，必须重新核算 `L1` 预算并收缩 `S_q` / `S_kv` 分块尺寸。
3. **核间同步死锁与踩踏风险**：AIC 读取 `L1 -> L0` 走 `PIPE_MTE1`，因此 AIC 侧等待须挂在 `PIPE_MTE1` 而非 `PIPE_MTE2`，且 `FLAG_AIV_L1_READY` 与 `FLAG_AIC_L1_CONSUMED` 必须按槽位号 `slot` 成对收发并在循环尾排空；若提前释放或挂错流水，会导致下一 Tile 数据静默覆写正在 `LoadDataToL0{A,B}Mx` 的 `L1` 块（精度随机漂移）或核间死锁。
4. **跨核 `dQ` 写回竞争**：`S2` 驻留意味着多个 `KV` 核同时向全局 `dQ` 归约，需配合 [多核原子写回对齐与波次错峰](../runtime/507035_atomic_add_datacopypad_32b_mte3_barrier_wave_l2_950.md) 控制 `L2` 写竞争与确定性误差。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`aic_mte2 workspace bottleneck`、`UB to L1 streaming MXFP8`、`FlashAttentionGrad intermediate P dS HBM`

## 相关知识

- 内置知识卡 `ops/ascendc/optimizations/ascendc_performance_strategy/fa_950/ub_to_l1_direct_cv_communication` 与 `ops/ascendc/optimizations/ascendc_performance_strategy/fa_950/cv_path_migration_buffer_manager`：阐述 `arch35` 通用 `UB -> L1` 通道、`TPipe` 统一 `A1` 分配与 `PIPE_MTE1` 消费等待基础（以稀疏前向 `BF16/FP16` `K_sel` 为例）；本卡聚焦 **5 矩阵乘 MXFP8 `FlashAttentionGrad` 反向**中 `S2（KV）` 外层常驻 `L1` 与内层 `(P, dS, dS^T)` + `E8M0` 尺度经 `CopyUbufToCbuf` 零 HBM 双缓冲直传的耦合流水及边界。
- [Ascend 950 MXFP8：E8M0 尺度 NZ 方向与 L1 双缓冲](../precision/mxfp8_cube_load_l0_mx_scale_dn_nd_to_nz_double_buffer_950.md)：`UB -> L1` 流式到达后，数据与 `E8M0` 尺度进入 `L0A/L0B` 的方向契约与双缓冲细节。
- [Ascend 950 原子写回：32B 对齐、MTE3 栅栏与 L2 错峰](../runtime/507035_atomic_add_datacopypad_32b_mte3_barrier_wave_l2_950.md)：`S2` 驻留模式下跨核 `dQ` `SetAtomicAdd<float>()` 的正确性与 `L2` 写命中率优化。
- 内置知识卡 `ops/ascendc/runbooks/performance/attention_vector_cost_fixed_frame_950dt`：前向注意力矢量侧在线重缩放成本分析，与本卡反向 `aic_mte2` 中间工作区瓶颈互补。
