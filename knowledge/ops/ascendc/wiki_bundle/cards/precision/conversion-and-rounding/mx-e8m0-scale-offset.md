---
title: MX 块量化 E8M0 scale 向上取整编码与多头 L1 NZ 偏移计算
summary: 实现 MXFP8 与 MXFP4 块量化矩阵乘时，E8M0 缩放指数必须按向上取整加 1 偏置编码，漏加 1 会把归一化值推入 NaN 区间产生 0x7F；L1 到 L0 加载须按数据类型区分 C0 元素宽、K_BASE 整除约束与多头 scale 的 B16 打包偏移。
use_when:
  - MXFP8 或 MXFP4 量化输出大面积出现 0x7F NaN，怀疑 E8M0 scale 指数偏小
  - 多 K 段或多 N 段 MX 矩阵乘在第 0 段正常、第 1 段起结果全部变 NaN
  - 多头注意力在 L1 连续拼接多头数据时，奇数头与偶数头交替出错
platforms: [950]
exec_model: [simd, cube]
scope: [kernel]
tags: [domain/precision, domain/compute-cube, mechanism/overflow, mechanism/nan-propagation, technique/align-tile, api/asc_copy_l12l0a_mx, api/asc_copy_l12l0b_mx, api/asc_copy_l12l0a, api/asc_mmad_mx]
status: stable
sources:
  - https://gitcode.com/cann/asc-devkit/blob/02af6bddfd75b48d17cd2ec0d4da5bb3700cde44/docs/zh/api/SIMD-API/c_api/cube_datamove/asc_copy_l12l0a_mx.md
  - https://gitcode.com/cann/asc-devkit/blob/02af6bddfd75b48d17cd2ec0d4da5bb3700cde44/docs/zh/api/SIMD-API/c_api/cube_datamove/asc_copy_l12l0b_mx.md
  - https://gitcode.com/cann/asc-devkit/blob/02af6bddfd75b48d17cd2ec0d4da5bb3700cde44/docs/zh/api/SIMD-API/c_api/cube_datamove/asc_copy_l12l0a/asc_copy_l12l0a_2d_arch_3510.md
  - https://gitcode.com/cann/asc-devkit/blob/02af6bddfd75b48d17cd2ec0d4da5bb3700cde44/docs/zh/api/SIMD-API/c_api/cube_compute/asc_mmad_mx.md
---

# MX 块量化 E8M0 scale 向上取整编码与多头 L1 NZ 偏移计算

## 适用条件

适用于 Ascend 950（dav-3510）上采用 OCP MX 块量化（32 元素一组、`fp8_e4m3fn_t` / `fp8_e5m2_t` / `fp4x2_e2m1_t` 与 `fp8_e8m0_t` 缩放因子）和 `asc_mmad_mx` 的 Cube 算子开发。公式源自 MX 量化规范与 asc-devkit v9.2.2 官方文档。

## 要点

**E8M0 缩放指数必须加 1 向上取整。** 块内最大绝对值 `amax` 的 FP32 移码指数为 `biased_exp_amax`，量化目标格式的最大指数为 `emax`（`fp8_e4m3` 为 8、`fp8_e5m2` 为 15、`fp4_e2m1` 为 2）。正确的 E8M0 字节编码为 `e8m0_byte = (biased_exp_amax - emax) + 1`。漏掉 `+ 1` 按向下取整编码时，`amax / decoded_scale` 会落入 `[dtype_max, 2 * dtype_max)`（例如 e4m3 的 `[448, 896)`），直接触发目标格式溢出生成 NaN（`0x7F`）。在 VF 内编码时，可将 FP32 向量按位重解释为 `uint32_t`，通过右移 23 位、掩码 `0xFF` 与标量加减完成计算，并妥善钳制全零块。

**核对 C0 元素宽、MX `K_BASE` 整除与多段偏移。** `asc_copy_l12l0a` / `asc_copy_l12l0b` 的 `k_start_position` 与 `k_step` 以 32B 的 C0 块为单位，不同类型每 C0 包含的元素数不同：`fp16`/`bf16` 为 16、`fp8`/`int8` 为 32、`fp4` 为 64、`fp32` 为 8；对 fp8 误用 16 会把 K 偏移砍半且无任何硬件报错。`asc_copy_l12l0a_mx` / `asc_copy_l12l0b_mx` 自身以 32B 缩放分形为单位（区别于普通 2D 数据加载的 512B 单位），多 K 段累加要求 `K_BASE % (32 / sizeof(dtype)) == 0`（fp8 须为 32 的倍数，fp4 须为 64 的倍数），且 `K <= 32` 时不能切多段。多 N 段加载 ScaleB 时，每段必须同步推进 `x_start_pos = nOff / 16`，漏推会导致第 0 段正常而后续 N 段全部 NaN。

**多头 L1 NZ 拼接须区分数据与 B16 打包 scale 的头偏移。** 多头共享一块 L1 缓冲按头连续存放 NZ 分形时，数据矩阵的第 `h` 个头偏移为 `h * mEff * C0_elems`（按元素计，`C0_elems` 随 dtype 取 16 或 32）；而经 `dn2nz` 按 B16 打包的缩放因子矩阵每个头偏移为 `h * mEff * scaleK_b16`（其中 `scaleK_b16 = (K / 32) / 2`）。混用两套偏移公式的典型症状是偶奇头交替正常与 NaN。

## 验证与边界

- MX 加载步距单位、ScaleA `16x2` 与 ScaleB `2x16` 分形映射、C0 字节宽均核对自 asc-devkit v9.2.2 官方文档。
- E8M0 加 1 偏置公式与多头偏移混用症状已在 950 MX 块量化矩阵乘与注意力场景复现验证；如果目标框架明确要求饱和截断而非向上取整缩放，需先对照参考量化模型确认口径。

## 来源与关联

- 来源：asc_copy_l12l0a_mx.md 与 asc_copy_l12l0b_mx.md 支持 32B 缩放分形单位与 `x_start_pos` 步进规则；asc_copy_l12l0a_2d_arch_3510.md 支持 512B 分形步距与 32B C0 单位；asc_mmad_mx.md 支持 32 元素块缩放矩阵乘约束。
- 量化参考模型口径差异排查见 [量化参考模型与核函数口径不一致的排查](../verification/quantization-reference-model-mismatch.md)。
- 手写位级转换与舍入见 [手写位级浮点转换与舍入边界](handwritten-float-cast-rne.md)。
