---
type: Runbook
title: "Ascend 950 BSN2 五张量零转置直读与 LoadDataToL0BMx 对角块步距修正"
description: "在 Ascend 950（dav-c310 / arch35）MXFP8 FlashAttentionGrad（D=128，C++ AIC 内核层 + Python SBH 打包层）中，把 BSND 直读扩展为 BSN2 全 5 路转置张量并同时覆盖 S2 与 S1 双体制，使反向打包 Transpose 下发归零；同时修复 256 行 ktL1 在因果对角块 kSplitSize=128 下通用 LoadDataToL0BMx 误算 srcStride 的静默读源错行缺陷。"
tags:
  - task.debugging
  - task.optimization
  - topic.compute.quantization
  - topic.data_movement.layout_transform
  - topic.programming_model.execution_unit.cube
  - topic.attention
status: draft
sources: []
created_at: "2026-11-28T04:35:00Z"
updated_at: "2026-12-10T03:51:00Z"
platforms:
  - "950"
---

# Ascend 950 BSN2 五张量零转置直读与 LoadDataToL0BMx 对角块步距修正

> **适用平台、版本与语言范围**：Ascend 950（`Ascend950DT_9582 32C exclusive card`，`dav-c310` / `arch35`，`32` AIC + `64` AIV）、CANN `9.3.0` 与 `9.2.0-B050`；模型/算子范围：MXFP8 `FlashAttentionGrad`（`D = 128`，`float8_e4m3fn` 数据 + `float8_e8m0fnu` 32 元素块尺度）。第 一、二 节为 **C++ AscendC AIC 设备内核层**（`src/fag/op_kernel/arch35/qfag_s2_stationary_mxfp8.h`、`qfag_s1_stationary_mxfp8.h`）；第 三 节为 **Python / `torch_npu` Host 打包层**（`src/fag/host/qwen_sbh_packer.py`，仅适用于连续 `B == 1` `SBH [S, 1, N*128]`）。
>
> **来源说明（2026-11-28，脱敏源码与产物指纹）**：全部 `msprof` 算子追踪、`ABCD-DCBA` 四路时延、23 形状 `0 ULP` 对比与 `.text` 字节切片指纹均取自独占物理卡实测与独立非作者复核：CANN 9.3.0 ELF `4fe6e0f256412d09bae1b4fd92e9d64c0cde81945f50ca6126045961ad30dc7c`、`R31_MSPROF_TRANSPOSE_ELIMINATION_PROOF.json`（`SHA-256: 3a2a6aa4fa59c7f4271a7ffed001f443e55736cf949a30b1a284810eb6f18a6c`）、`R31_BSN2_PARITY_AND_CERTIFIED_BITEXACT.json`（`SHA-256: 6cce58aff12079798569bdb9fc421e9a02583d19440572c05e072e9dbd651c4d`）及 `R31_282F89311_BENCHMARK_REPORT.json`（`SHA-256: 9bdc1edaea0b373e3631b1dd2e1484713546b20a979649cf0630428f0da45b9b`）；本卡以 `draft` 收录。

## 适用场景

1. **拼接双轴量化后仍残留 `4` 次 `Transpose` / `Permute` 算子吞噬中短序列收益**：即便将反向 `[Q, dO, K, V]` 合并为 1 次二维双轴量化，Host 侧为凑齐 `BNSD` 布局仍对 `(q_t, do_t)`、`v_t`、`k_t`、`k_descale_t` 下发 `4` 次 `TransposeAiCore`，在 `4K–8K` 块上额外消耗 `0.15–0.22 ms`。
2. **`k_t` 改为 `BSND` 直读入 `256` 行 `ktL1` 后，无掩码全过但因果注意力 `dQ` 大幅失真**：在 `skipDiagCurr` 因果对角块将 `LoadDataToL0BMx` 的 `kSplitSize` 从 `256` 缩减到 `128` 时，出现无报错的读源错行。

## 一、`LoadDataToL0BMx` 在 `256` 行 `L1` 分块做 `kSplitSize = 128` 局部加载时的步距陷阱（C++ AIC 层）

### 1. 因果对角块静默错行根因

在 `BSN2` 直读路径中，AIC 通过 `CopySingleMatrixNDToNZ<fp8_e4m3fn_t>`（`rowKVStride = tN2 * 128`，`dstNzC0Stride = 256`）将 `[B, S_kv, N_kv, 128]` 的 `k_t` 直接搬入 `256` 行高的 `ktL1` 分形缓冲，并通过 `CopySingleMXScaleNDToNZ(..., srcStride = tN2 * 256, dstNzRows = 4)` 将 `[B, S_kv/32, N_kv, 128, 2]` 的 `k_descale_t` 搬入 `ktsDst`。此时 `ktL1` 在物理内存中的分形列步距**固定由缓冲区满高度 `dstNzC0Stride = 256` 决定**：
- 数据分形每列跨 `256 / 16 = 16` 个 `16×32 B` 分形块（`pB.srcStride = 16`）；
- `E8M0` 尺度分形每列跨 `4` 个尺度块（`mxB.srcStride = 4`）。

然而，上游通用模板 `LoadDataToL0BMx(..., kSplitSize)`（`matmul.h:360`）在 `ifTranspose == true` 时按**本次传输长度 `kSplitSize`** 推算源步距：`srcStride = kSplitSize >> 4`。
- 在非对角完整块（`kSplitSize = 256`）上，`256 >> 4 == 16`，恰好与物理缓冲高度一致，无掩码用例全部正常；
- 在因果对角半块（`skipDiagCurr == true`，仅加载前 `kSplitSize = 128` 行）上，通用接口把 `pB.srcStride` 误设为 **`128 >> 4 = 8`**、把 `mxB.srcStride` 误设为 **`2`**，导致第 2 个及后续 `32 B` 列切片从 `ktL1` 的第 `128` 行偏移处错读了下半块数据，引发因果块 `dQ` 结构性错位！

### 2. `LoadKtBsn2ToL0BMx` 固定物理源步距与分步跨度实现

必须将**传输迭代次数（由 `kSplitSize` 决定）**与 **`L1` 物理列步距（由 `dstNzC0Stride = 256` 决定）**显式解耦：

```cpp
// C++ AscendC AIC (qfag_s2_stationary_mxfp8.h & qfag_s1_stationary_mxfp8.h):
// 针对 dstNzC0Stride == 256 的 ktL1 + dstNzRows == 4 的 ktsL1，兼容 kSplitSize == 128 (因果对角) 与 256 (满块)
__aicore__ inline void LoadKtBsn2ToL0BMx(
    const LocalTensor<fp8_e4m3fn_t>& l0bDst,
    const LocalTensor<fp8_e4m3fn_t>& ktL1Src,
    const LocalTensor<uint8_t>& ktsL1Src,
    const uint32_t kSplitSize)
{
    LoadData2DParamsV2 pB;
    pB.mStartPosition = 0;
    pB.kStartPosition = 0;
    pB.mStep = static_cast<uint16_t>(kSplitSize >> 4U); // 128 -> 8, 256 -> 16
    pB.kStep = 4;                                       // D = 128 -> 4 * 32B
    pB.srcStride = 16;                                  // 固定按 dstNzC0Stride=256 (256/16=16)，严禁随 kSplitSize 减半!
    pB.dstStride = pB.mStep;
    pB.ifTranspose = true;
    LoadData(l0bDst, ktL1Src, pB);

    LoadData2dMxParams mxB;
    mxB.xStartPosition = 0;
    mxB.yStartPosition = 0;
    mxB.xStep = 2;
    mxB.yStep = static_cast<uint16_t>(kSplitSize >> 6U); // 128 -> 2, 256 -> 4
    mxB.srcStride = 4;                                   // 固定按 dstNzRows=4，严禁在 kSplitSize=128 时降为 2!
    mxB.dstStride = mxB.yStep;
    LoadDataMx(l0bDst, ktsL1Src, mxB);
}
```

## 二、仅在 AIC 侧解析 `0x42534E32`（`'BSN2'`）贯通 `S2` 与 `S1`（零 AIV / VF 扰动）

将 `metadata` 指针同时传入 `RunCleanS2StationaryMxfp8` 与 `RunCleanS1StationaryMxfp8`，且**仅在 `#ifdef __DAV_C310_CUBE__`（AIC 侧）读取 `metadata[0]`**：

```cpp
// AIC 侧统一准入校验（AIV 与 __simd_vf__ 零改动，保持机器码与父版逐字节一致）：
const bool strideSafe = ((tN * 128U) < 65536U) && ((tN2 * 128U) < 65536U);
const bool isBsn2 = (metadataGm != nullptr) && strideSafe &&
                    (reinterpret_cast<const __gm__ int32_t*>(metadataGm)[0] == 0x42534E32);
const uint32_t rowQStride  = isBsn2 ? (tN  * 128U) : 128U;
const uint32_t rowKVStride = isBsn2 ? (tN2 * 128U) : 128U;
// q_t / do_t 按 rowQStride 直读；v_t / k_t 按 rowKVStride 直读；k_descale_t 按 rowKVStride*2 直读。
```

- **零寄存器溢出与可逆构建保证**：因 `AIV` 与 `__simd_vf__` 未新增任何分支或标量参数，CANN `9.3.0` 与 `9.2.0` 编译产物的 AIV `.text`（`185,796 B`）及 `SIMD_VF` `.text`（`44,744 B` / `72,452 B`）与父版 **SHA-256 100% 逐字节相同**（`vf_r232 = 0 B`，`VMINS_EXACT = 316`），且 `-DQFAG_R31_BSN2=0` 逐字节还原父版 ELF。

## 三、Python Host `B=1 SBH` 零转置切片信令（`Transpose` `4.0 -> 0.0`）

```python
# Python / torch_npu (qwen_sbh_packer.py, 仅限 B==1 连续 SBH 且 D==128):
use_bsn2 = (
    bsn2_enabled
    and nkv >= 8 and nq >= 8
    and (nq * 128) % 512 == 0 and (nkv * 128) % 512 == 0
    and max(nq, nkv) * 128 < 65536
)
# use_bsn2 为真时：q_t, do_t, k_t, v_t 与 k_descale_t 直接对双轴量化输出做零拷贝 .view(...)，
# 传入预缓存设备常量 int32 metadata[0] = 0x42534E32，0 次 post-quant Transpose/Permute!
```

## 验证信号

- **`msprof` 硬件追踪实证（`Transpose` `4.0 -> 0.0`）**：在 `4K×4K` 与 `16K×16K` 含打包反向上，每次反向调用的 `TransposeAiCore` 数量由父版的 **`4.0` 降至精确 `0.0`**，整次含打包反向仅剩 `ConcatD` + `DynamicMxQuantWithDualAxis` + `QuantFlashAttnGradCustom` 三步（来源平台：Ascend 950；证据等级：artifact_verified）。
- **23 形状 `0 ULP` 对齐与 20 形状 `160/160 PASS`**：19 个 Qwen `S2` 形状、2 个 `S1` 形状（`32:8` GQA 与 `16:16` 矩形）及 2 个 `B=2` 形状上，`BSN2` 与 `BNSD`（`metadata[0]=0`）在独占驻留梯度上达到 **`0 ULP`（`torch.equal`）**；20 个 Qwen 形状双标杆 `160/160 PASS`（`0` 非有限值）（来源平台：Ascend 950；证据等级：artifact_verified）。
- **同卡四路 `ABCD-DCBA` 端到端反超**：全局 `8K / 16K` CP2 含打包总耗时由 `2.024 / 4.622 ms` 降至 **`1.824 / 4.433 ms`**（`16K` 含打包反向 **`3.124 ms` 首次反超 `HiF8` `3.251 ms`**，`16K/32K/64K` 含打包总时间 `1.20x / 1.30x / 1.33x` BF16 全拿第一）；单块 `4K×4K` 无掩码（`1.298 ms` vs `BF16` `1.370 ms`，`1.06x`）与 `6144×6144` 因果（`1.489 ms` vs `BF16` `1.598 ms`，`1.07x`）均在含打包口径下反超 `BF16`（来源平台：Ascend 950；证据等级：artifact_verified）。

## 失效边界

1. **`N_kv < 8` 或未对齐 `512 B` L2 扇区时严禁启用 `BSN2`**：在 `5:5`（`640 B` 跨扇区分裂）或 `16:2` GQA（`256 B` 小张量跨步驱逐）上必须保持 `metadata[0] = 0`（走 `BNSD` 转置路径），否则触发 `MTE2` L2 扇区退化。
2. **`Nd2NzParams.srcDValue` 的 `uint16_t` `< 65,536` 硬上限**：`tN * 128` 与 `tN2 * 128` 必须同时 `< 65536`（`D=128` 1B FP8 下 `N <= 511`），Host 与 Device 两侧均须保留 `strideSafe` 守卫防止 `uint16_t` 截断。
3. **`LoadKtBsn2ToL0BMx` 的 `srcStride = 16 / 4` 绑定于 `256` 行 `ktL1` 槽位高度**：`pB.srcStride = 16` 与 `mxB.srcStride = 4` 由 `dstNzC0Stride = 256`（`256 / 16 = 16`）与 `dstNzRows = 4` 导出；若其他算子将 `L1` 分块高度改为 `H_l1`（例如 `128` 行），必须按 `pB.srcStride = H_l1 / 16`、`mxB.srcStride = H_l1 / 64` 同步换算，禁止跨分块高度硬编码常数 `16`。
4. **Python `ConcatD` 层的超短块含打包下发底噪边界（C++ 单 `OpCommand` 零 D2D 拷贝路径已下探至全局 `8K` CP2 `1.554 ms` 追平 `BF16`）**：仅在 Python 层清零 `Transpose` 但保留 `ConcatD + DynamicMxQuantWithDualAxis` 时，全局 `8K` CP2 含打包停在 `1.824 ms`（`0.85x` BF16 `1.558 ms`，较 `HiF8` `2.616 ms` 快 `1.43x`）；进一步在 C++ 扩展层改为单 `OpCommand` + `64` 行整除零 D2D 拷贝原位量化 + 按流暂存池后，`ConcatD` 与 `MEMCPY_ASYNC` 均归零，全局 `8K` CP2 含打包降至 `1.554 ms`（`1.00x` 反超 `BF16` `1.559 ms`），仅 `2K×2K` 独立单块低于免量化 `BF16`。
5. **Python `B == 1` 连续 `SBH` 前提**：零拷贝 `SBH` 切片仅在 `B == 1`、`is_contiguous()` 且 `D == 128` 时成立；`B > 1` 严禁直接 `.view()` 混排样本轴与序列轴。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`0x42534E32 BSN2 zero-transpose backward`、`LoadDataToL0BMx kSplitSize 128 srcStride 8 vs 16`、`LoadKtBsn2ToL0BMx skipDiagCurr causal dQ mismatch`、`CopySingleMXScaleNDToNZ dstNzRows 4 k_descale_t BSND`、`MXFP8 FlashAttentionGrad 4 Transpose to 0 msprof`

## 相关知识

- [Ascend 950 BSND 跨步 ND2NZ 扇区拐点与 GQA 波次门控](bsnd_direct_stride_nd2nz_512b_l2_sector_and_gqa_wave_gate_950.md)：给出 `N_kv >= 8 && (N*128)%512==0` 的 `512 B` L2 扇区物理阈值（3 张量 `0x42534E44`）；漏看易在 `5:5` 或 `16:2` 形状误开 `BSN2` 造成 `+0.23~0.26 ms` 退化。
- 关联候选卡 `mxfp8_cube_load_l0_mx_scale_dn_nd_to_nz_double_buffer_950`（Ascend 950 MXFP8：E8M0 尺度 NZ 方向与 L1 双缓冲）：给出 `CopySingleMXScaleNDToNZ` / `DNToNZ` 与规约轴配对规则；漏看易将 `k_descale_t` 尺度轴颠倒引发 `rel_l2 > 0.1` 失真。
- 关联候选卡 `cpp_opcommand_zero_d2d_mx_quant_stream_scratch_arena_and_ring_qpre_950`（Ascend 950 C++ 单 OpCommand 零 D2D 拷贝量化、按流暂存池与 Ring 驻留切片复用）：在本卡 `BSN2` 零转置基础上进一步清零 C++ Host 侧 `ConcatD`、`MEMCPY_ASYNC`（`6.0->0.0`）与 `recordStream` 抖动，使全局 `8K` CP2 含打包达 `1.554 ms`（`1.00x` BF16）；漏看会在 `8K` CP2 白付 `0.27 ms` 拼接拷贝税并在 `32K` 多付 `1.02 GiB` HBM 读写。
