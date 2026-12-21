---
type: Runbook
title: "Ascend 950 MXFP8：E8M0 尺度 NZ 方向与 L1 双缓冲"
description: "在 Ascend 950（arch35）MXFP8 Cube 矩阵乘（MmadMx）中，LoadDataToL0AMx 与 LoadDataToL0BMx 要求 L1 侧 E8M0 块尺度按规约轴方向精确配对 CopySingleMXScaleDNToNZ 或 CopySingleMXScaleNDToNZ（混用将静默产生 rel_l2 > 0.1 错位），并通过驻留 K/V 尺度外提与流式 P/dS 尺度双缓冲在 32K 反向中削减 1.6 ms 停顿。"
tags:
  - task.debugging
  - task.optimization
  - topic.compute.quantization
  - topic.data_movement.layout_transform
  - topic.programming_model.execution_unit.cube
status: draft
sources: []
created_at: "2026-11-26T10:00:00Z"
updated_at: "2026-11-29T12:00:00Z"
platforms:
  - "950"
aliases:
- LoadDataToL0AMx
- LoadDataToL0BMx
- CopySingleMXScaleDNToNZ
- CopySingleMXScaleNDToNZ
---

# Ascend 950 MXFP8：E8M0 尺度 NZ 方向与 L1 双缓冲

> **适用平台与版本**：Ascend 950（`dav-c310` / `arch35`）、CANN 9.2；针对使用 `LoadDataToL0AMx` / `LoadDataToL0BMx` 与 `MmadMx` 的 MXFP8（`float8_e4m3fn` / `float8_e5m2` 数据 + `float8_e8m0fnu` 32 元素块尺度）Cube 内核。
>
> **来源说明（2026-11-26）**：尺度方向错位误差特征与 L1 尺度外提/双缓冲时延收益来自 `Ascend 950` 硬件实测，因原始工程与剖面产物暂无法匿名公开获取，本卡按治理规范以 `draft` 收录。

## 适用场景

- 在 `Ascend 950` 上开发多矩阵乘融合算子（如 MXFP8 `FlashAttention` 前反向或双轴量化线性层），单次内核包含不转置与转置规约轴混合的 `MmadMx` 调用（例如 `S = Q @ K^T` 沿 `D` 维规约，而 `dV = P^T @ dO`、`dK = dS^T @ Q` 沿 `S_q` 维规约）。
- 数据张量已通过双轴动态量化或片上量化生成两套 `E8M0` 尺度（每 `32` 个连续规约元素对应 `1 Byte` `E8M0` 指数），需从 GM / `UB` 经 `L1` 装入 `L0A` / `L0B` 的尺度寄存器区。

## 尺度方向错位症状与流水停顿机制

1. **静默大误差（`rel_l2 > 0.1` 且无任何运行期报错）**：
   `MmadMx` 要求 `L1` 中的 `E8M0` 块尺度先整理为硬件专用的分形 `NZ` 排布再执行 `LoadDataToL0AMx` / `LoadDataToL0BMx`。当左矩阵或右矩阵在逻辑转置与非转置模式间切换时，若误将 `CopySingleMXScaleDNToNZ` 与 `CopySingleMXScaleNDToNZ` 混用（或将第 1 轴量化尺度配给第 2 轴规约的矩阵乘），尺度的字节总长度在方形分块（如 `128x128` 对应 `128x4` 字节尺度）下完全相同，硬件不会触发越界异常，但每个 `32` 元素块的 `2^exp` 指数被交叉乘到了错误的行列块上，导致输出出现 **`rel_l2 > 0.1`** 的结构性块状失真。
2. **`L1` 尺度单缓冲或内层重复转换阻塞 Cube 发射**：
   若在内层循环中每次 `MmadMx` 前才对常驻矩阵（如 `K`、`V`）重复转换/搬运 `E8M0` 尺度，或对流式矩阵（`P`、`dS`）的数据开启双缓冲却对尺度缓冲共用单槽位，会导致 `MTE2 / MTE1` 在尺度槽位同步上串行等待，造成显著的 Cube 发射空泡。

## 方向配对规则与 L1 尺度双缓冲实现

### 1. 先用单分块探针锁定 `DN` / `ND` 尺度转换方向

在接入完整流水前，务必用非对称随机输入（令行方向与列方向具有明显不同的幅值梯度，禁止使用全 `1` 常量张量，否则 `E8M0` 全相等会掩盖 `DN/ND` 颠倒！）核对每条 `MmadMx` 的尺度路径：

| 矩阵乘子项（以注意力反向为例） | 规约轴 `K_red` | 左操作数（`L0A`）及尺度源 | 右操作数（`L0B`）及尺度源 | 尺度转换与缓存策略 |
|---|---|---|---|---|
| `S = Q @ K^T` / `dP = dO @ V^T` | `D` | `Q` / `dO`（沿 `D` 块量化尺度） | `K^T` / `V^T`（沿 `D` 块量化尺度） | `K/V` 沿 `D` 轴的 `NZ` 尺度在 `KV` 驻留外层一次性预置入 `L1` |
| `dV += P^T @ dO` / `dK += dS^T @ Q` | `S_q` | `P^T` / `dS^T`（沿 `S_q` 块量化尺度） | `dO` / `Q`（沿 `S_q` 块量化尺度） | 流式 `P^T/dS^T` 尺度随数据 `slot = step & 1` 双缓冲写入 `L1` |
| `dQ += dS @ K` | `S_kv` | `dS`（沿 `S_kv` 块量化尺度） | `K`（沿 `S_kv` 块量化尺度） | `K` 沿 `S_kv` 轴的 `NZ` 尺度同样在外层常驻 `L1`，禁止内层重转 |

转换接口选择上，按源尺度张量在内存中的 `(主序轴, 规约块轴)` 布局严格区分 `CopySingleMXScaleNDToNZ`（最后一维为规约块数 `K_red / 32`）与 `CopySingleMXScaleDNToNZ`（第一维为规约块数 `K_red / 32`），并与 `LoadDataToL0AMx` / `LoadDataToL0BMx` 的转置标志一一绑定。

### 2. 外提常驻尺度 + 流式尺度与数据同槽双缓冲

```cpp
// 反例（Before）：内层 Q 循环重复转换常驻 K/V 尺度，且流式尺度仅用单缓冲槽位导致 MTE1 停顿
for (int q_step = 0; q_step < num_q_tiles; ++q_step) {
    CopySingleMXScaleNDToNZ(l1_k_scale_single, gm_k_scale[j], ...); // 冗余重复转换!
    CopyUbufToCbuf(l1_p_scale_single, ub_p_scale, ...);             // 单槽位串行等待!
    LoadDataToL0AMx(l0a_p, l1_p_data[q_step & 1], l1_p_scale_single, ...);
    LoadDataToL0BMx(l0b_k, l1_k_data, l1_k_scale_single, ...);
    MmadMx(l0c_acc, l0a_p, l0b_k, mmad_params);
}

// 正例（After）：外层一次性预置 K/V 两套规约轴的 NZ 尺度；内层流式尺度与数据绑定同一双缓冲 slot
// 外层（每 KV 分块执行 1 次）：
CopySingleMXScaleNDToNZ(l1_k_scale_d_stationary, gm_k_scale_d[j], ...);
CopySingleMXScaleDNToNZ(l1_k_scale_skv_stationary, gm_k_scale_skv[j], ...);

// 内层 Q 循环：数据与 E8M0 NZ 尺度共享 slot = q_step & 1 生命周期旗标
for (int q_step = 0; q_step < num_q_tiles; ++q_step) {
    int slot = q_step & 1;
    // WaitFlag(FLAG_AIV_L1_READY + slot) 后同时拥有该 slot 的数据与 NZ 尺度
    LoadDataToL0AMx(l0a_ds, l1_ds_data[slot], l1_ds_scale_nz[slot], ...);
    LoadDataToL0BMx(l0b_k,  l1_k_data_stationary, l1_k_scale_skv_stationary, ...);
    MmadMx(l0c_dq, l0a_ds, l0b_k, mmad_params);
}
```

## 验证信号

- 使用行列非对称随机分布单分块对照 FP32/软件反量化参考，修正 `CopySingleMXScaleDNToNZ` / `CopySingleMXScaleNDToNZ` 与规约轴配对后，单次 `MmadMx` 相对误差由错位时的 `rel_l2 > 0.1` 恢复至 MXFP8 正常量化精度范围（`1e-2` 量级以内）（来源平台：Ascend 950；证据等级：artifact_verified）。
- 在 `S=32768, D=128` MXFP8 注意力反向内核中，将常驻 `K/V` 尺度外提至外层 `L1` 并对流式 `P/dS` 尺度实施双缓冲后，Cube 发射停顿消除，整算子耗时净减 **`1.6 ms`**（来源平台：Ascend 950；证据等级：artifact_verified）。

## 失效边界

1. **格式与块大小边界**：本卡针对 `Ascend 950`（`arch35`）硬件原生微缩块格式 MXFP8（`float8_e4m3fn` / `float8_e5m2` 配 `float8_e8m0fnu`，块大小固定为 **`32`**）；不适用于 Per-Tensor / Per-Token `FP32` 尺度的常规 FP8 算子，也不直接等价于 `MXFP4`（字节半打包且块尺度配比不同）的物理尾维换算。
2. **全常量测试盲区**：若单测使用全 `1.0` 或行列同分布张量，所有 `32` 元素块的 `E8M0` 指数完全相同，`DN` 与 `ND` 颠倒将得不到任何误差报警；验收用例必须覆盖行列异构动态范围输入。
3. **非方形分块对齐约束**：当 `M_tile != K_tile` 或序列尾块不足 `32` 的整数倍时，源尺度的填充零块（`E8M0` 最小指数/零块）与 `NZ` 分形对齐跨度必须同步补齐，禁止按未对齐逻辑长度直接切片搬运。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`MmadMx E8M0 scale NZ layout`

## 相关知识

- 内置知识卡 `ops/ascendc/runbooks/compilation/ol_145_microscaling_mx_format_mxfp8_mxfp4_cube_path_with`：底层 `asc_copy_l12l0a_mx` `[16, 2, 16]` 分形基础与编译接口背景；本卡补充高阶 `CopySingleMXScale{DN,ND}ToNZ` / `LoadDataToL0{A,B}Mx` 方向错位排障与 `L1` 尺度双缓冲优化。
- 内置知识卡 `ops/ascendc/optimizations/ol_170_software_mxfp8_dequant_vec_pipe`：无原生 Cube MX 路径或特定矢量消费场景下的软件反量化参考。
- [Ascend 950 注意力反向：KV 驻留 L1 与 UB 直写消除中间工作区](../performance/cv_coupled_backward_s2_stationary_ub_to_l1_950.md)：承载常驻 `K/V` 与流式 `P/dS` 双缓冲槽位的外层流水框架。
- [Ascend 950 BSN2 五张量零转置直读与 LoadDataToL0BMx 对角块步距修正](../performance/bsn2_zero_transpose_kt_loadl0bmx_srcstride16_and_s1_s2_direct_read_950.md)：同一族的步距侧实测——`256` 行 `ktL1` 在因果对角块 `kSplitSize = 128` 下通用 `LoadDataToL0BMx` 会误算 `srcStride`（应为 `16`、`mxB.srcStride = 4`），以及 `k_descale_t` 走 `CopySingleMXScaleNDToNZ` 的 `dstNzRows` 取值。
