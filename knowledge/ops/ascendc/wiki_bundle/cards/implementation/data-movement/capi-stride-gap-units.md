---
title: C API 搬运接口 stride 与 gap 单位及 0 值语义对照
summary: dav-3510 上各类 C API 搬运接口的步距单位与 0 值含义差异极大，包括字节行距、32B 尾到头间隔、512B 分形步距、64B L0C 步距、32B C0 步距与元素步距，混用会导致首行正常而后续行静默错位或广播。
use_when:
  - 跨搬运接口切换时分不清 stride 按字节、32B 块、64B、512B 还是元素计
  - 把 gap=0 当成广播或把 NDDMA 步距 0 当成连续读取导致数据错位
  - 规则整块循环想区分 asc_copy_gm2ub 与 asc_copy_gm2ub_align 的选用边界
platforms: [950]
exec_model: [simd, cube]
scope: [kernel]
tags: [domain/data-movement, mechanism/dma-stride, mechanism/dma-alignment, technique/batch-copy, api/asc_copy_gm2ub_align, api/asc_copy_ub2ub, api/asc_copy_l12l0a, api/asc_copy_l0c2gm, api/asc_ndim_copy_gm2ub]
status: stable
sources:
  - https://gitcode.com/cann/asc-devkit/blob/02af6bddfd75b48d17cd2ec0d4da5bb3700cde44/docs/zh/api/SIMD-API/c_api/vector_datamove/asc_copy_gm2ub_align/asc_copy_gm2ub_align_arch_3510.md
  - https://gitcode.com/cann/asc-devkit/blob/02af6bddfd75b48d17cd2ec0d4da5bb3700cde44/docs/zh/api/SIMD-API/c_api/vector_datamove/asc_copy_ub2ub.md
  - https://gitcode.com/cann/asc-devkit/blob/02af6bddfd75b48d17cd2ec0d4da5bb3700cde44/docs/zh/api/SIMD-API/c_api/cube_datamove/asc_copy_l12l0a/asc_copy_l12l0a_2d_arch_3510.md
  - https://gitcode.com/cann/asc-devkit/blob/02af6bddfd75b48d17cd2ec0d4da5bb3700cde44/docs/zh/api/SIMD-API/c_api/cube_datamove/asc_copy_l0c2gm/asc_copy_l0c2gm_arch_3510.md
  - https://gitcode.com/cann/asc-devkit/blob/02af6bddfd75b48d17cd2ec0d4da5bb3700cde44/docs/zh/api/SIMD-API/c_api/vector_datamove/asc_ndim_copy_gm2ub.md
---

# C API 搬运接口 stride 与 gap 单位及 0 值语义对照

## 适用条件

适用于 Ascend 950（dav-3510）上直接编写 SIMD 与 Cube C API 数据搬运代码。结论来自 asc-devkit v9.2.2 官方文档的参数定义与地址递推公式，不覆盖 2201 旧架构与 Basic API 的封装行为。

## 要点

**先查清步距单位、测距基准与连续取值。** 同一架构下不同搬运族的步距编码并不统一，常见错因是把头到头行距写成尾到头间隙，或把元素数写成字节数。

| 接口族 | 关键参数 | 单位 | 测距基准 | 连续取值 | 0 值含义 |
| --- | --- | --- | --- | --- | --- |
| `asc_copy_gm2ub_align` 10 参 / `asc_copy_ub2gm_align` 7 参 | `src_stride`、`dst_stride` | 字节 | 头到头行距 | 等于 `burst_len` | 重复读或覆盖同行 |
| `asc_copy_ub2ub` 6 参 | `burst_len`、`src_gap`、`dst_gap` | 32B 块 | 尾到头间隙 | 0 | 连续紧密衔接 |
| `asc_copy_l12l0a` / `asc_copy_l12l0b` 2D 8 参 | `src_stride`（int16_t）、`dst_stride`（uint16_t） | 512B 分形 | 头到头步距 | 1 | 重复同分形 |
| `asc_copy_l12l0a_mx` / `asc_copy_l12l0b_mx` | 位置与 stride | 32B 缩放分形 | 头到头步距 | 1 | 重复同缩放分形 |
| `asc_copy_gm2l1_nd2nz` / `asc_copy_gm2l1_dn2nz` | GM 侧 `src_d_value`；L1 侧 `dst_nz_*_stride` | GM 字节；L1 32B C0 | 各自维距 | 按元素宽与 16 行对齐 | 0 易致 L1 静默重叠 |
| `asc_copy_l0c2gm` / `asc_copy_l0c2l1` / `asc_copy_l0c2ub` | `src_stride`；`dst_stride` | 源 64B；目的元素数 | 源块距；目的行距 | 目的按列宽 | 源 0 重复读 |
| `asc_ndim_copy_gm2ub`（`asc_set_ndim_loop*_stride`） | `src_stride`、`dst_stride` | 元素个数 | 维步距 | 1 | 外层 loop1 到 4 为广播 |

**核对三个高频换算公式。** `asc_copy_ub2ub` 6 参按 `addr_i = base + i * (burst_len + gap) * 32` 递推，其中 `burst_len` 和 `gap` 均以 32B 块计。`asc_copy_l0c2gm` 的 `src_stride` 按 64B 计而 `dst_stride` 按目的元素个数计，两者单位不对称，切勿都除以 32 或都乘元素字节宽。`asc_copy_gm2ub_align` 10 参只要 `left_padding_num` 或 `right_padding_num` 非零，就会忽略 `enable_constant_pad` 并读取 `asc_set_copy_pad_val` 设定的填充值。

**整块循环优先走对齐搬运快路径。** 当主循环主体部分满足 32B 起始对齐与 32B 整数倍长度时，主循环使用 `asc_copy_gm2ub` 与 `asc_copy_ub2gm`，仅在非 32B 对齐尾块切换 `asc_copy_gm2ub_align` 与 `asc_copy_ub2gm_align`。多行搬运的 UB 行距按 64B 对齐通常比最小 32B 对齐更利于突发传输。

## 验证与边界

- 单位表与公式均直接核对自 asc-devkit v9.2.2 官方文档；具体重载的参数顺序、位宽上限与对齐条件，应结合头文件注释索引逐条确认。
- NDDMA 的 loop0 步距 0 在 950 上不广播，只在外层 loop1 到 loop4 生效；跨步 2D 对齐搬运的大行数边界随版本变化，上板前需用目标 shape 实测。

## 来源与关联

- 来源：asc_copy_gm2ub_align_arch_3510.md 支持 GM 到 UB 对齐搬运的字节步距与填充开关规则；asc_copy_ub2ub.md 支持 32B 块尾到头 gap 公式；asc_copy_l12l0a_2d_arch_3510.md 支持 512B 分形步距与有符号无符号类型差异；asc_copy_l0c2gm_arch_3510.md 支持源 64B 与目的元素数的不对称单位；asc_ndim_copy_gm2ub.md 支持元素步距定义。
- 面向 DataCopyExtParams 的尾块上取整与多核写回边界见 [DataCopyExtParams 步距单位随方向变：尾块 32B 上取整多读与多核写覆盖](datacopyextparams-stride-tail-round.md)。
- NDDMA 的最内层步距与填充细节见 [NDDMA 尾轴要显式右填充，最内层 srcStride=0 不广播而是连读](nddma-config-padding-broadcast.md)。
