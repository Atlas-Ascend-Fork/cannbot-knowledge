---
title: RegBase 动态量化窄化与 pack_quarter 转 INT8
summary: 950 RegBase VF 输出连续 int8：FP32 用 asc_float2int32_rn_sat 钳 [-128,127] 后经 asc_storealign_pack_quarter 每 VL 压写 64B；FP16 经 asc_half2int8_rn 打包；Basic API 为 DIST_PACK4_B32。
use_when:
  - 量化结果写 UB 出现字节交错、极端值翻号或截断回绕
  - asc_storealign_pack_quarter 报 32B 对齐错或混淆 offset 单位
platforms: [950]
exec_model: [regbase, simd]
scope: [kernel]
tags: [domain/compute-regbase, domain/precision, mechanism/saturation, mechanism/dma-alignment, api/asc_float2int32_rn_sat, api/asc_storealign_pack_quarter, api/asc_half2int8_rn, api/DIST_PACK4_B32]
status: stable
sources:
  - asc-devkit@f0163f918570fe7d3d63c034ce28b80ade33bf08:include/c_api/reg_compute/store/storealign.h
---

# RegBase 动态量化窄化与 pack_quarter 转 INT8

## 适用条件

- Ascend 950（dav-3510）AIV `__simd_vf__` 将量化结果打包为连续 int8 写 UB；A2/A3/310P 不支持 `asc_storealign_pack_quarter`。

## 要点

**高精路径：** `asc_float2int32_rn_sat` 仅饱和到 `INT32`（NaN→0），须先钳 `[-128,127]` 再压写 64B（FP16 快路径可用 `asc_float2half_ro` + `asc_half2int8_rn`；Basic API 对应 `DIST_PACK4_B32`）：

```cpp
for (uint16_t i = 0; i < iters; ++i) { // VF 归纳变量须为 uint16_t
    uint32_t off = static_cast<uint32_t>(i) * 64u;
    vector_bool m = asc_update_mask_b32(remain);
    vector_int32_t q = asc_float2int32_rn_sat(asc_mul(x_f32, inv_scale, m), m);
    asc_max_scalar(q, q, -128, m);
    asc_min_scalar(q, q, 127, m);
    asc_storealign_pack_quarter(reinterpret_cast<__ubuf__ int32_t*>(y_ub + off), q, m);
}
```

| 报错/现象 | 根因 | 修复 |
| --- | --- | --- |
| 极端值翻号回绕 | 漏 `[-128,127]` 钳制致低 8b 截断 | 补 `asc_max_scalar(-128)` / `asc_min_scalar(127)` |
| UB 对齐异常 | `dst` 未 32B 对齐或误把 `offset` 当字节 | `y_ub+off` 64B 步进；`int32_t offset` 单位 4B 元素 |
| 同 UB 复读脏值 | `VEC_STORE` 后缺屏障 | 复读前插 `asc_mem_bar(VST_VLD)` |

## 验证与边界

- 950（dav-3510）AddRmsNormDynamicQuant 与 `rms_norm_quant.asc` 实测通过；`mask=0` 保留 UB 原值，写 GM 仅搬有效字节 `n`。

## 来源与关联

- 来源：storealign.h（`asc-devkit`）。
- 关联：[量化输出 cast 链](../../precision/conversion-and-rounding/quantization-cast-chains.md)、[跨位宽 Cast](../../precision/conversion-and-rounding/cross-width-cast-stride.md)。
