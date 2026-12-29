---
title: SIMT 与 SIMD 混合核内同步：asc_vf_call、MTE 流水事件与屏障域
summary: Ascend 950 同一 AIV 混用 __simt_vf__、__simd_vf__ 与 MTE2/MTE3 时，块内用 asc_syncthreads（禁置发散分支、无 sync_workitems），VF 与 MTE 经 PIPE_MTE2/PIPE_V/PIPE_MTE3 配对事件衔接，跨核消费须 asc_threadfence 加核间同步。
use_when:
  - 排查 SIMT SIMD 混合同步、syncthreads 失效、共享 UB 脏读或 SIMT compile __simt_vf__ VF_CALL
  - 查 asc_syncthreads / sync_workitems 同步例子、asc_vf_call 与 MTE 流水及内外层内置变量边界
platforms: [950]
exec_model: [simt, simd, regbase]
scope: [kernel, cross-core]
tags: [domain/compute-simt, domain/synchronization, mechanism/pipe-dependency, mechanism/deadlock, technique/explicit-sync, api/asc_vf_call, api/asc_syncthreads, api/asc_threadfence, api/asc_sync_notify, api/asc_sync_wait, api/asc_copy_gm2ub_align, api/asc_copy_ub2gm_align]
status: stable
sources:
  - asc-devkit@f0163f918570fe7d3d63c034ce28b80ade33bf08:docs/zh/guide/programming_guide/programming_model/ai_core_simt_programming/synchronization.md
  - asc-devkit@f0163f918570fe7d3d63c034ce28b80ade33bf08:docs/zh/guide/programming_guide/language_extension/simd_simt_hybrid_builtin_keywords.md
  - asc-devkit@f0163f918570fe7d3d63c034ce28b80ade33bf08:examples/05_simd_simt_hybrid/00_introduction/simd_simt_gather_and_adds/gather_and_adds.asc
  - asc-devkit@f0163f918570fe7d3d63c034ce28b80ade33bf08:examples/05_simd_simt_hybrid/02_best_practices/simd_simt_softmax/softmax_ub.h
---

# SIMT 与 SIMD 混合核内同步：asc_vf_call、MTE 流水事件与屏障域

## 适用条件

- Ascend 950（DAV_3510）`__global__ __vector__` 单核内混排 `__simt_vf__`、`__simd_vf__` 与 `asc_copy_gm2ub_align` / `asc_copy_ub2gm_align`（MTE2/MTE3）搬运；A2/A3 不适用。

## 要点

同核连续 `asc_vf_call` 均走 `PIPE_V` 串行，但与 `PIPE_MTE2`/`PIPE_MTE3` 异步并行。`__simt_vf__` 仅可调 `__simt_callee__`/`__callee__`，不可与 `__simd_vf__` 互相嵌套；外层用 `block_idx`/`block_num`，VF 内用 `threadIdx`/`blockDim`（不混用）。

| 交互边界 | 正确原语 | 常见误用 |
| --- | --- | --- |
| 同 Block 线程经 UB 交换 | `asc_syncthreads()`（必要时加 `asc_threadfence_block()`） | 放进 `if (tid<n)` 死锁；误写 `sync_workitems` |
| Scalar 写 UB → VF 读 UB | `asc_sync_data_barrier(DSB_UB)` 或 `PIPE_S→PIPE_V` | 依赖书写顺序致 VF 读旧值 |
| MTE2 ↔ VF ↔ MTE3 复用 UB | `asc_sync_notify` + `asc_sync_wait`（`PIPE_MTE2/V/MTE3`） | 仅靠 `asc_vf_call` 顺序漏事件 |
| SIMT 写 GM → MTE/跨核读 | `asc_threadfence()` + `asc_sync_inter_arrive/wait` | 漏 fence 致写滞留 DCache |

```cpp
__global__ __vector__ void hybrid_kernel(__gm__ float* in, __gm__ uint32_t* idx, __gm__ float* out, uint32_t n) {
    asc_init(); extern __ubuf__ float ub[];
    uint32_t m = n / static_cast<uint32_t>(block_num);
    asc_vf_call<simt_gather>(dim3(1024), in, idx, ub, m); // SIMT VF 首参为 dim3
    uint32_t vl = asc_get_vf_len() / sizeof(float);
    asc_vf_call<simd_adds>(ub, ub, m, vl, static_cast<uint16_t>((m + vl - 1) / vl));
    asc_sync_notify(PIPE_V, PIPE_MTE3, EVENT_ID0); asc_sync_wait(PIPE_V, PIPE_MTE3, EVENT_ID0);
    asc_copy_ub2gm_align(out + m * block_idx, ub, 1, m * sizeof(float), NORMAL_FIRST_VICTIM, 0, 0);
}
```

## 验证与边界

- 乒乓流水退出前须把预置 `EVENT_ID0/1` 全部 `asc_sync_wait` 配平；跨核共享 GM 须配 `asc_threadfence()` 与 `SetScheduleMode(1)`。

## 来源与关联

- 来源：synchronization.md、simd_simt_hybrid_builtin_keywords.md、gather_and_adds.asc、softmax_ub.h（`asc-devkit`）。
- 关联：[SIMT 写 GM 后 MTE 读可见性](simt-mte-shared-ub-sync.md)、[SIMT 多核同步与事件链](../../design/simt-programming/multi-core-workspace-sync.md)、[SIMT 辅助函数属性误标](../../debugging/compile-errors/simt-vf-helper-attribute-misuse.md)。
