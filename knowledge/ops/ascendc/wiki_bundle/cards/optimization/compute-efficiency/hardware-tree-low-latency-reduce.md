---
title: "以硬件树形归约替代手写标量累加缩短归约依赖链长"
summary: "针对 sum/max/min 归约中手写逐元素循环造成累加器 RAW 串行链过长的问题，改用硬件树形归约原语将依赖深度从 N 降至 log N，并结合分片累加、尾块掩码与 partial 合并保证精度与覆盖。"
use_when:
  - "归约算子在 VECTOR 泳道呈现周期性累加器写回等待空泡，或仍使用手写循环逐元素归约"
  - "aiv_vec_ratio 偏高且 vec_reduce_sum、vec_reduce_max 等归约类指令占显著比例"
platforms: [a2, a3, 950]
exec_model: [simd, regbase]
scope: [kernel]
tags: [domain/compute-vector, mechanism/instruction-throughput, technique/vectorize-scalar]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/vec-07-low-latency-reduce.md"
---

# 以硬件树形归约替代手写标量累加缩短归约依赖链长

## 适用条件

- **适用代际**：通用方法（arch22 / arch35）；具体 API、指标和阈值按目标核验，示例或实测仅代表所标平台。
- **适用 bound**：VEC

- 算子含 reduction（sum/max/min），且实现是**手写 for 循环逐元素累加**。
- VECTOR 泳道出现因累加器写回等待的周期性空泡（归约串行链长）。
- `aiv_vec_ratio` 高，归约类指令（`vec_reduce_sum`/`vec_reduce_max`）占比可观。

## 要点

### 机理与适用逻辑

局部 Reg 归约可减少逐元素串行依赖。完整张量通过分片累加、尾块掩码和 partial 合并完成，并核对归约范围与数值顺序。

### 实施改法

DAV_3510 float 累加示例（supported_dtypes: `float`）。src 起点 32B 对齐、容量按完整 256B load 预留；dst 是可写且按 store 原型对齐的 UB 输出。padding 即使为 NaN 也不参与归约；count=0 写 0。

```cpp
#include "c_api/asc_simd.h"

__simd_vf__ void SumFloatVf(__ubuf__ float* dst, __ubuf__ float* src, uint32_t count)
{
    uint32_t fullCount = 64;
    vector_bool fullMask = asc_update_mask_b32(fullCount);
    vector_float accumulator;
    vector_float zeros;
    asc_duplicate_scalar(accumulator, 0.0f, fullMask);
    asc_duplicate_scalar(zeros, 0.0f, fullMask);
    uint32_t remaining = count;
    for (uint32_t offset = 0; offset < count; offset += 64) {
        vector_bool mask = asc_update_mask_b32(remaining);
        vector_float values;
        vector_float validValues;
        asc_loadalign(values, src + offset);
        asc_select(validValues, values, zeros, mask);
        asc_add(accumulator, accumulator, validValues, fullMask);
    }
    vector_float result;
    asc_reduce_sum(result, accumulator, fullMask);
    asc_storealign_1st(dst, result);
}
```

来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_reduce/asc_reduce_sum.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_broadcast/asc_duplicate_scalar.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_permute_sel/asc_select.md`。2201 使用其 Vector 原型重新规划，不直接套 Reg 示例。

## 验证与边界

### 观测与验收

msprof `aiv_time`：手写标量归约 → 硬件 `局部求和与 partial 合并`，消除逐元素 V_S/S_V 同步与串行链。**待实测**（预期：归约元素数越大，树形化收益越明显）。

### 停止规则与边界

- 改变累加次序不保证 bit 一致，精度标准按算子要求。
- bf16 不在此原型的直接归约集合，必要扩位须逐项核实。
- 结果只有 lane 0，需要广播时使用 asc_duplicate。
- 全宽累加前把无效输入通道置零，避免 mask 零化丢失前轮累计值。

## 来源与关联

- 原始技术参考：[`vec-07-low-latency-reduce.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/vec-07-low-latency-reduce.md)（自单核流水优化技术库沉淀为独立知识卡，CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](../../implementation/compute/scalar-reduction-vector-tree.md)。
