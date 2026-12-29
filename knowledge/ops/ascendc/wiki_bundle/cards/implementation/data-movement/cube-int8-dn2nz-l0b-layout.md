---
title: Cube int8 DN2NZ 与 L1→L0B 排布搬运及 K 尾块
summary: 950 Cube int8 需 L0B 32×16 Zn（C0=32B）。B[K,N] 优先 asc_copy_gm2l1_dn2nz 配不转置 asc_copy_l12l0b 省转置；nd2nz 配 asc_copy_l12l0b_transpose 时 b8 强制 m_step 为偶数。
use_when:
  - 950 int8 矩阵乘不确定 B 选 dn2nz 还是 nd2nz+l12l0b_transpose
  - int8 调 asc_copy_l12l0b_transpose 错位或 K 非 32 对齐尾块污染
platforms: [950]
exec_model: [cube]
scope: [kernel]
tags: [domain/compute-cube, domain/data-movement, mechanism/dma-alignment, mechanism/dma-stride, api/asc_copy_gm2l1_dn2nz, api/asc_copy_l12l0b_transpose, api/asc_copy_l12l0b, api/asc_set_gm2l1_nz_para, api/asc_mmad]
status: stable
sources:
  - asc-devkit@f0163f918570fe7d3d63c034ce28b80ade33bf08:include/c_api/cube_datamove/cube_datamove.h
---

# Cube int8 DN2NZ 与 L1→L0B 排布搬运及 K 尾块

## 适用条件

- Ascend 950（dav-3510）AIC int8 矩阵乘权重 B 排布搬运与 K 尾块处理；2201 不支持 `asc_copy_gm2l1_dn2nz`。

## 要点

**NZ2ZN 选路（int8：`C0=32B`，L1 Nz=`16×32`，L0B Zn=`32×16`）：**
- `B[K,N]`（DN）：优先 `dn2nz(n=TileN,d=TileK,src_d=N)` → `asc_copy_l12l0b`；备选 `nd2nz(n=TileK,d=TileN)` → `asc_copy_l12l0b_transpose`（**b8 要求 `m_step%2==0`**）。
- `B[N,K]`（ND）：`nd2nz(n=TileN,d=TileK,src_d=K)` → `asc_copy_l12l0b`。K 尾块 `d_value=valid_k` 自动零填至 32B，`asc_mmad` 传 `ceil_align(valid_k,32)`。

```cpp
asc_set_gm2l1_nz_para(1, 1, static_cast<uint16_t>(kTileN), 0);
asc_copy_gm2l1_dn2nz(b_l1, b_gm + k_off * N + n_base, N, NORMAL_FIRST_VICTIM, valid_n, valid_k, 0, false);
asc_sync_notify(PIPE_MTE2, PIPE_MTE1, EVENT_ID0);
asc_sync_wait(PIPE_MTE2, PIPE_MTE1, EVENT_ID0);
asc_copy_l12l0b(b_l0, b_l1, 0, 0, kTileN / 16u, kTileK / 32u, kTileN / 16u, kTileN / 16u);
```

| 报错/现象 | 根因 | 修复 |
| --- | --- | --- |
| `l12l0b_transpose` 错位 | b8 转置 `m_step` 为奇数 | `kTileK` 按 32 对齐或改 `dn2nz+l12l0b` |
| L1 静默写坏 | `dst_nz_c0_stride < ceil_align(n_value,16)` | 调大 `nz_para` 第 3 参数 |
| L0B 步长错 | `dst_stride=0` 或按字节传 | 按 512B 分形计且 `dst_stride>=1` |

## 验证与边界

- 950（dav-3510）GroupedMatmulSwigluQuant 改 `dn2nz+l12l0b` 后 20/20 通过（7076.7→343.3 µs）；`enable_small_c0` 仅 `d_value<=4` 合法。

## 来源与关联

- 来源：cube_datamove.h（`asc-devkit`）。
- 关联：[C API 步长单位](capi-stride-gap-units.md)、[Cube Tiling 链接](../compute/cube-restricted-tiling-link.md)。
