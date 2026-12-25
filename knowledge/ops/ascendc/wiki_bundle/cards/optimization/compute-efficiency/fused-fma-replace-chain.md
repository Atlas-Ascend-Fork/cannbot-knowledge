---
title: "RegBase 热循环使用 asc_fma 与 asc_madd 合并乘加指令链"
summary: "在 DAV_3510 的 RegBase 向量热循环中，将相邻且中间乘积仅被紧邻加法消费的 asc_mul 与 asc_add 合并为单条 asc_fma 或 asc_madd 融合指令，直接减半乘加指令数并核验舍入精度差异。"
use_when:
  - "Ascend 950 上 aiv_vec_ratio 偏高且 VECTOR 泳道存在大量相邻的 asc_mul 与 asc_add 指令对"
  - "需要确认使用 asc_fma 或 asc_madd 替代拆开乘加时参数顺序及单次舍入对精度的影响"
platforms: [950]
exec_model: [regbase]
scope: [kernel]
tags: [domain/compute-regbase, domain/compute-vector, mechanism/instruction-throughput, api/asc_fma, api/asc_madd]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/vec-03-fused-instr.md"
---

# RegBase 热循环使用 asc_fma 与 asc_madd 合并乘加指令链

## 适用条件

- **适用代际**：arch35（A5 / DAV_3510）独占；该做法依赖 RegBase / Reg C API / VF，不用于 arch22 实现。
- **适用 bound**：VEC

- VECTOR 泳道上有**成对相邻、可合并的算子**（`asc_mul` 后紧接 `asc_add` 等）。
- hot loop 中乘法结果只被紧邻的加法消费，且融合不改变所需精度；按 C API 原型和流水依赖显式安排同步。
- `aiv_vec_ratio` 高，Compute 占总时间 >60%，指令数偏多。

## 要点

### 机理与适用逻辑

`asc_fma` 的返回值为 src0×src1+src2，合并浮点乘加；与先乘后加的舍入可能不同。`asc_madd` 是 dst+=src0×src1，不可把 bias、weight 和旧 dst 随意换位。

### 实施改法

DAV_3510 float 示例。输入已 broadcast 到相同 shape；所有 UB 起点至少 32B 对齐，容量按完整 256B load 向上预留。示例 supported_dtypes: `float`，其它重载以源文档为准。

```cpp
#include "c_api/asc_simd.h"

__simd_vf__ void AffineFloatVf(__ubuf__ float* dst, __ubuf__ float* src,
    __ubuf__ float* weight, __ubuf__ float* bias, uint32_t count)
{
    uint32_t remaining = count;
    for (uint32_t offset = 0; offset < count; offset += 64) {
        vector_bool mask = asc_update_mask_b32(remaining);
        vector_float xReg;
        vector_float weightReg;
        vector_float biasReg;
        asc_loadalign(xReg, src + offset);
        asc_loadalign(weightReg, weight + offset);
        asc_loadalign(biasReg, bias + offset);
        vector_float result = asc_fma(xReg, weightReg, biasReg, mask);
        asc_storealign(dst + offset, result, mask);
    }
}
```

在 Kernel 完成 MTE2→V 依赖后用 `asc_vf_call<AffineFloatVf>(dst, src, weight, bias, count)` 调用，写回前完成 V→MTE3；不需要 C++ tensor 包装器。来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_fused/asc_fma.md`。

## 验证与边界

### 观测与验收

msprof `aiv_time`：独立乘加 → Reg C API asc_fma，外部同类改造实测约 **-40%**（作为预期方向，非本库实测；须以本 case 上板 `aiv_time` 前后确认）。

### 已使用乘加时先核对指令

比较原地累加和返回新结果的写法时，固定操作数角色、精度、掩码及非活跃通道语义。核对`设备反汇编`里的乘加、复制及累加依赖。KimiDeltaAttention 在 Ascend950PR、CANN 9.3.0 上的一个缩放 VF 中，状态更新或投影从 `asc_mula` 改为 `asc_fma`，对应 VF 的完整机器字摘要都与原版相同。若出现计时差，先查实际调用、融合边界和噪声。

### 停止规则与边界

- `asc_fma(x,w,b,mask)` 是 x×w+b，不是 x×b+w。
- 不将 `asc_madd` 的 dst 累加语义冒充本公式。
- 不对不同 dtype 套用示例的 64 个 float 通道。
- mask 不保护完整 load 越界；UB 按寄存器容量补齐。
- 融合舍入与性能需用本算子的精度标准和真机数据验证。

## 来源与关联

- 原始技术参考：[`vec-03-fused-instr.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/vec-03-fused-instr.md)（自单核流水优化技术库沉淀为独立知识卡，CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](regbase-dual-dispatch-limits.md)。
