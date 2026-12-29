---
title: AIC_ONLY 纯 Cube 核编程边界：入口声明、blockDim 与存储通路约束
summary: Ascend 950 纯 Cube 直调用 __global__ __cube__（等价 __mix__(1,0)），工程化用 KERNEL_TASK_TYPE_DEFAULT(KERNEL_TYPE_AIC_ONLY)；Host blockDim 直接为 AIC 核数，核内仅可用 L1/L0/FixPipe，严禁 UB/Vector/SIMT。
use_when:
  - 编写 AIC_ONLY cube kernel，确认入口修饰符、Host blockDim 与 GetCoreNumAic 口径
  - 排查纯 Cube 核内误用 UB/Vector/SIMT 报错，或对比 KERNEL_TYPE_AIC_ONLY 与 MIX_AIC_1_2 边界
platforms: [950]
exec_model: [cube]
scope: [kernel, host]
tags: [domain/compute-cube, domain/kernel-launch, mechanism/platform-capability, mechanism/address-space, api/KERNEL_TYPE_AIC_ONLY, api/KERNEL_TASK_TYPE_DEFAULT, api/asc_copy_gm2l1_nd2nz, api/asc_mmad, api/asc_copy_l0c2gm]
status: stable
sources:
  - asc-devkit@f0163f918570fe7d3d63c034ce28b80ade33bf08:docs/zh/guide/programming_guide/language_extension/simd_builtin_keywords.md
  - asc-devkit@f0163f918570fe7d3d63c034ce28b80ade33bf08:docs/zh/api/SIMD-API/basic_api/tool_interface/execution_mode/set_Kernel_type.md
  - asc-devkit@f0163f918570fe7d3d63c034ce28b80ade33bf08:docs/zh/guide/programming_guide/programming_model/ai_core_simd_programming/c_pointer_programming/cube_matrix_computation.md
---

# AIC_ONLY 纯 Cube 核编程边界：入口声明、blockDim 与存储通路约束

## 适用条件

- Ascend 950（DAV_3510，AIC:AIV=1:2）纯矩阵乘或仅需 Cube+FixPipe 写回的算子；若含 Vector 后处理或 SIMT 逻辑则改用 MIX 核。

## 要点

**入口与核数：** AIC:AIV=1:2，Host `blockDim` 按 **AIC 核数**（`GetCoreNumAic()`）切分，勿误用 `GetCoreNumAiv()`。跨 AIC 硬同步工程化用 `KERNEL_TYPE_MIX_AIC_1_0`；任一 MIX 类型须设非零 workspace（>=16/32B）；多 TilingKey 须设 `KERNEL_TASK_TYPE_DEFAULT`。

| 模式 | 入口声明 | `blockDim` 口径 |
| --- | --- | --- |
| 直调（`.asc`） | `__global__ __cube__`（等价 `__mix__(1, 0)`） | 直接等于 AIC 核数 |
| aclnn 工程化 | `__global__ __aicore__` + `KERNEL_TASK_TYPE_DEFAULT(KERNEL_TYPE_AIC_ONLY)` | `GetCoreNumAic()` |

**存储与 3510 通路红线：** AIC 无 `__ubuf__`/Vector/SIMT。可用 L1（`__cbuf__` 512KB Nz）、L0A（`__ca__` 64KB **3510 为 Nz**非 Zz）、L0B（`__cb__` 64KB Zn）、L0C（`__cc__` 256KB Nz）、BiasTable/FixPipe（各 4KB）。3510 已删 `GM→L0A/B` 与 `L1→GM`，必须走 **GM → L1 → L0A/B → L0C → FixPipe → GM**：

```cpp
__global__ __cube__ void gemm_aic_only(__gm__ half* a, __gm__ half* b, __gm__ float* c, uint32_t m, uint32_t n, uint32_t k) {
    asc_init();
    __cbuf__ half l1a[128 * 64], l1b[64 * 128]; // 32B 对齐 Nz
    __ca__ half l0a[128 * 64]; __cb__ half l0b[64 * 128]; __cc__ float l0c[128 * 128]; // 512B/1024B 对齐
    // GM->L1 (asc_copy_gm2l1_nd2nz) -> L1->L0 (asc_copy_l12l0a/b) -> asc_mmad -> FixPipe (asc_copy_l0c2gm)
}
```

## 验证与边界

- 用 `msprof` 确认 `Task Type` 仅 `AI_CORE` 无空转 AIV；需要非线性激活/动态量化时切 `__mix__(1, 2)` 经 `L0C→UB` 或 GM workspace 接力。

## 来源与关联

- 来源：simd_builtin_keywords.md、set_Kernel_type.md、cube_matrix_computation.md（`asc-devkit`）。
- 关联：[核配比与 AIV 利用率](../../optimization/tiling-and-dispatch/kernel-ratio-aiv-utilization.md)、[Cube 到 Vector 接力流水](../../optimization/pipeline/cube-vector-handoff-pipeline.md)、[FixPipe 随路量化](../../optimization/compute-efficiency/fixpipe-inline-quant-cast.md)。
