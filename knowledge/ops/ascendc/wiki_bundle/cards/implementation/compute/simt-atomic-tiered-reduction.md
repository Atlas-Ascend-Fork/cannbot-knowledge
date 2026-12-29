---
title: SIMT 原子操作分层抗竞争、空间dtype矩阵与返回值禁忌
summary: Ascend 950 SIMT 原子操作中 int64/uint64/float2 仅支持 GM，half/bfloat16_t 的 asc_atomic_add 返回值不准确严禁使用且丢弃返回值指令更优；GM 原子按 L2 128B Sector 串行，高竞争须 Warp→UB→GM 三级聚合。
use_when:
  - Scatter/Histogram/EmbeddingBag/Unique/TopK 查 simt atomic、simt ub atomic 或 asc_atomic_add
  - 排查 atomicAdd 返回值异常、int64 写 UB 报错或高竞争 GM 原子耗时飙升
platforms: [950]
exec_model: [simt]
scope: [kernel, cross-core]
tags: [domain/compute-simt, domain/synchronization, mechanism/cross-iteration-race, mechanism/cache-thrashing, technique/keep-resident, api/asc_atomic_add, api/asc_atomic_cas, api/asc_atomic_max, api/asc_syncthreads, api/asc_threadfence]
status: stable
sources:
  - asc-devkit@f0163f918570fe7d3d63c034ce28b80ade33bf08:include/simt_api/device_atomic_functions.h
  - asc-devkit@f0163f918570fe7d3d63c034ce28b80ade33bf08:docs/zh/api/SIMT-API/atomic_operations/asc_atomic_add.md
  - asc-devkit@f0163f918570fe7d3d63c034ce28b80ade33bf08:docs/zh/api/SIMT-API/atomic_operations/atomic_operations_intro.md
---

# SIMT 原子操作分层抗竞争、空间dtype矩阵与返回值禁忌

## 适用条件

- Ascend 950（DAV_3510）`__simt_vf__` / 纯 SIMT 并发读改写（`asc_atomic_add` / `asc_atomic_max` / `asc_atomic_cas` 等，旧 `AtomicAdd` 计划废弃）；仅支持 `__ubuf__`/`__gm__`，A2/A3 与 Host 内存不适用。

## 要点

头：`simt_api/device_atomic_functions.h`（`half`/`bf16` 另引 `asc_fp16.h`/`asc_bf16.h`）。GM 原子经 L2 按 **128B Sector** 串行，高竞争须按 **寄存器/Warp → `__ubuf__` 块内原子 → 每 Block 汇总 `__gm__`** 三级聚合：

| 类型 | 支持空间 | 返回值与注意点 |
| --- | --- | --- |
| `int32/uint32/float` | `__ubuf__` & `__gm__` | 返回旧值；**不用返回值可生成更优指令** |
| `half`, `bfloat16_t` | `__ubuf__` & `__gm__` | **返回值不准确，严禁使用**；高精度升 `float` |
| `half2`, `bfloat16x2_t` | `__ubuf__` & `__gm__` | 返回准确（丢弃更优），须 4B 对齐 |
| `int64/uint64` / `float2` | **仅 `__gm__`** | 禁写 UB；`float2` 走软件仿真改拆 `float` |

```cpp
__simt_vf__ __launch_bounds__(512) inline void histogram_tiered(
    __gm__ const uint32_t* keys, __ubuf__ uint32_t* ub_h, __gm__ uint32_t* gm_h, uint32_t n, uint32_t bins) {
    for (uint32_t b = threadIdx.x; b < bins; b += blockDim.x) ub_h[b] = 0U;
    asc_syncthreads();
    for (uint32_t i = blockIdx.x * blockDim.x + threadIdx.x; i < n; i += gridDim.x * blockDim.x)
        if (keys[i] < bins) asc_atomic_add(ub_h + keys[i], 1U); // 丢弃返回值更优
    asc_syncthreads();
    for (uint32_t b = threadIdx.x; b < bins; b += blockDim.x)
        if (ub_h[b] != 0U) asc_atomic_add(gm_h + b, ub_h[b]);
    asc_threadfence(); // 仅后续有 MTE/跨核消费 gm_h 时必需
}
```

## 验证与边界

- 原子不替代 `asc_syncthreads()` 且不保顺序；窄整型（`int8/16`）升 32b 或用 `asc_atomic_cas`。必测全热点冲突与全分散用例；桶超动态 UB 上限时改分片多轮扫。

## 来源与关联

- 来源：device_atomic_functions.h、asc_atomic_add.md、atomic_operations_intro.md（`asc-devkit`）。
- 关联：[SIMD/SIMT 散写原子契约](atomic-add-scatter-accumulation-contracts.md)、[SIMT 写侧散写冲突选型](simt-stride-write-conflict.md)、[Warp Shuffle 归约](../../design/simt-programming/warp-shuffle-vote-reduce.md)。
