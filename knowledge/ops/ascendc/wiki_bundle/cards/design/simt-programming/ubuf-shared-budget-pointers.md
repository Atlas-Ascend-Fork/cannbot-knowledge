---
title: SIMT UB 共享内存上限、__ubuf__ 指针传参与向量化访存边界
summary: Ascend 950 SIMT 共享 UB 与 8KB 预留及 32~128KB DCache 共用 256KB，静态+动态 UB 上限 216KB（超限报 ret 107000）；VF 传参上限 26×32bit 且指针须标 __ubuf__/__gm__，连续访存用 16B 对齐 float4/int4 配 asc_ldcg/asc_ldca。
use_when:
  - 查询 ubuf simt、SIMT DCache 默认大小、静态/动态 UB 248KB 预算或超限报错 107000
  - 排查 SIMT VF 参数个数限制、__ubuf__ 指针约束或 SIMT vector load 向量化访存
platforms: [950]
exec_model: [simt]
scope: [kernel, host]
tags: [domain/compute-simt, domain/memory-layout, mechanism/ub-capacity, mechanism/address-space, mechanism/bandwidth-bound, api/extern, api/asc_ldcg, api/asc_ldca, api/float4, api/int4]
status: stable
sources:
  - asc-devkit@f0163f918570fe7d3d63c034ce28b80ade33bf08:docs/zh/guide/programming_guide/programming_model/ai_core_simt_programming/memory_hierarchy.md
  - asc-devkit@f0163f918570fe7d3d63c034ce28b80ade33bf08:docs/zh/guide/programming_guide/language_extension/simd_simt_hybrid_builtin_keywords.md
  - asc-devkit@f0163f918570fe7d3d63c034ce28b80ade33bf08:include/simt_api/device_functions.h
  - asc-devkit@f0163f918570fe7d3d63c034ce28b80ade33bf08:examples/05_simd_simt_hybrid/02_best_practices/simd_simt_softmax/softmax_ub.h
---

# SIMT UB 共享内存上限、__ubuf__ 指针传参与向量化访存边界

## 适用条件

- Ascend 950（DAV_3510）纯 SIMT 或 SIMD+SIMT 混合 kernel 规划 `__ubuf__`、动态 UB 启动、VF 传参与 GM 向量化读写；A2/A3 不适用。

## 要点

**256KB UB 分区：** 静态 UB → 动态 UB（32B 对齐）→ 8KB 预留（6KB 栈 + 2KB Ascend C）→ DCache（32~128KB）：
`DCache = min(256KB - static_ub - dyn_ub - 8KB, 128KB)`，须满足 `static_ub + dyn_ub <= 216KB`（超限启动报 `ret 107000`，越界踩踏 DCache）。禁用 `asc_get_phy_buf_addr` 与数组声明混用。

**传参与向量访存：** VF 传参上限 `26×32bit`（104B，64 位指针占 2 槽），过多应打包传指针；`__simt_vf__`/`__simt_callee__` 指针须显式标 `__gm__`/`__ubuf__`（`__simt_vf__` 返回 `void`、禁引用）。连续 GM 访存用 16B 对齐 `float4`/`int4`/`uint4` 配 `asc_ldcg`（L2）或 `asc_ldca`（DCache+L2）：

```cpp
extern __ubuf__ char dynamic_buf[]; // <<<blocks, dyn_ub_size, stream>>> 传入，32B 对齐
__simt_vf__ __launch_bounds__(512) inline void vec_copy_float4(
    __gm__ const float* src, __gm__ float* dst, uint32_t n_vec4) {
    for (uint32_t i = blockIdx.x * blockDim.x + threadIdx.x; i < n_vec4; i += gridDim.x * blockDim.x) {
        float4 v = asc_ldcg(reinterpret_cast<__gm__ float4*>(const_cast<__gm__ float*>(src)) + i);
        reinterpret_cast<__gm__ float4*>(dst)[i] = v; // 须 16B 对齐，尾块标量收尾
    }
}
```

| 报错/现象 | 根因 | 修复 |
| --- | --- | --- |
| 启动报 `ret 107000` | `static+dyn > 216KB` 致 DCache<32KB | 缩减共享 UB 或改 128KB DCache |
| 参数编译失败/溢出 | 超 `26×32bit` 或漏 `__ubuf__`/`__gm__` | 打包结构体传指针并显式标地址空间 |
| 访存慢/回退仿真 | 热点用 `long4`/`ulong4` 或非 16B 对齐 | 改 `float4`/`int4`，尾块标量处理 |

## 验证与边界

- 编译加 `--cce-res-usage` 核对每线程寄存器、静态 UB 与栈占用，并覆测非 16B 对齐地址与尾块；随机查表场景宜将静态+动态 UB 控在 `<=120KB` 以留满 128KB DCache。

## 来源与关联

- 来源：memory_hierarchy.md、simd_simt_hybrid_builtin_keywords.md、device_functions.h、softmax_ub.h（`asc-devkit`）。
- 关联：[核内多线程共享 UB](intra-core-shared-ub.md)、[128B DCache 读放大](dcache-128b-sector-amplification.md)、[SIMT+SIMD 混合同步](../../implementation/sync-and-pipeline/simt-simd-hybrid-sync.md)。
