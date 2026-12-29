---
title: MoE Gating TopK+Softmax 的 C API 向量排序
summary: 950 MoE Softmax+TopK：RegBase VF 算 FP32 Softmax 并将尾专家填 -inf，接 asc_sync_pipe(PIPE_V)、asc_bitsort（32 元素 8B 降序）、4 路 asc_mrgsort4 归并与 asc_gather 解交织。
use_when:
  - MoE 门控标量选 top-k 致 aiv_scalar_ratio 偏高
  - asc_bitsort/asc_mrgsort4 遇 8B 步长、valid_bit 或尾专家误选
platforms: [950]
exec_model: [regbase, simd]
scope: [kernel]
tags: [domain/compute-vector, domain/compute-regbase, mechanism/scalar-bound, mechanism/repeat-mask, api/asc_bitsort, api/asc_mrgsort4, api/asc_gather, api/asc_sync_pipe]
status: stable
sources:
  - asc-devkit@f0163f918570fe7d3d63c034ce28b80ade33bf08:include/c_api/vector_compute/compute/vector_sort.h
---

# MoE Gating TopK+Softmax 的 C API 向量排序

## 适用条件

- Ascend 950（dav-3510）专家数 `E`（32~2048）单行可驻 UB 的 MoE Softmax+TopK；`E<=32` 可直接单轮 `asc_bitsort`。

## 要点

VF 算 FP32 Softmax，`[E,padded_E)`（32 对齐）填 `-__builtin_inff()` → `asc_sync_pipe(PIPE_V)` → `asc_bitsort` 产 **8B `(float,uint32_t)`** → 树形 `asc_mrgsort4` → VF `asc_gather` 按 `2*i`/`2*i+1` 取 top-k：

```cpp
asc_sync_pipe(PIPE_V);
asc_bitsort(rec, scores, idx, chunks); // 每块32元素，8B记录=2 float
for (uint32_t b = 0, off = 0; b < q_cnt; b += 4u) {
    uint32_t g = (q_cnt - b > 4u) ? 4u : (q_cnt - b);
    __ubuf__ float* out = dst + off * 2u; // q_cnt>4 时 dst 须与输入 qp 不重叠
    if (g == 1u) { asc_copy_ub2ub(out, qp[b], ql[b] * 8u); off += ql[b]; }
    else {
        __ubuf__ float* sq[4] = {out, out, out, out}; uint16_t ln[4] = {}; uint32_t sum = 0u;
        for (uint32_t i = 0; i < g; ++i) { sq[i] = qp[b + i]; ln[i] = ql[b + i]; sum += ln[i]; }
        asc_mrgsort4(out, sq, 1u, ln[0], ln[1], ln[2], ln[3], false, (1u << g) - 1u);
        off += sum;
    }
}
asc_sync_pipe(PIPE_V);
```

| 报错/现象 | 根因 | 修复 |
| --- | --- | --- |
| `asc_mrgsort4` 崩/错 | `valid_bit==1` 或 `sq` 未全初始化 | `g==1` 改 `asc_copy_ub2ub`，`g∈{2,3,4}` 设 `3/7/15` |
| `q_cnt>4` 丢前组 | 漏递加 `off` 或 `dst` 与 `qp` 重叠 | 每组按总长度 `off += sum` 并用双缓冲乒乓归并 |
| 负分选尾专家/错位 | 尾槽填 0 或漏 8B 步长 | `[E,padded_E)` 填 `-__builtin_inff()`；`float*` 乘 `2u` |

## 验证与边界

- 950 MoeGatingTopKSoftmax 20/20：77.068→42.661 µs（−44.6%）；`asc_bitsort` 须 32B 对齐、`repeat∈[0,255]`。

## 来源与关联

- 来源：vector_sort.h（`asc-devkit`）。
- 关联：[硬件排序与 TopK](../../implementation/compute/hardware-sort-topk-primitives.md)、[softmax 特殊值](../../precision/special-values/softmax-inf-nan-model.md)。
