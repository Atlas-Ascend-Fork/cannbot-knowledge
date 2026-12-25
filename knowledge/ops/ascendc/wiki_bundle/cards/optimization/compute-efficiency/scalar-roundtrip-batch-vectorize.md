---
title: "消除循环内标量 UB 往返改用寄存器广播与批量向量计算"
summary: "针对 per-row 归约后将标量取回 Scalar 计算再写回 UB 引发频繁 V_S/S_V 流水排空的问题，改用局部归约留在寄存器 lane 0 后以 asc_duplicate 广播并批量向量计算，彻底消灭标量往返。"
use_when:
  - "SCALAR 或 SCALARLDST 泳道繁忙且频繁出现 V_S 与 S_V 跨流水同步排空"
  - "dynamic quant 或 per-row scale 算子在行循环中逐行取标量算倒数再乘回向量"
platforms: [a2, a3, 950]
exec_model: [simd, regbase]
scope: [kernel]
tags: [domain/compute-vector, domain/compute-regbase, mechanism/scalar-bound, technique/vectorize-scalar, api/asc_duplicate]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/vec-04-scalar-roundtrip-vectorize.md"
---

# 消除循环内标量 UB 往返改用寄存器广播与批量向量计算

## 适用条件

- **适用代际**：通用方法（arch22 / arch35）；具体 API、指标和阈值按目标核验，示例或实测仅代表所标平台。 RegBase / Reg C API / VF 部分仅适用于 arch35。
- **适用 bound**：VEC / Scalar

- SCALAR/SCALARLDST 泳道忙、出现 **V_S/S_V 同步**；VF/行循环内有 从 UB 取标量、算完再经 UB 写回的 per-row round-trip。
- 跨向量与标量的数据依赖需要按实际生产者/消费者建立同步，把 VECTOR 流水反复排空。
- 常见于 dynamic quant / per-row scale 类：行内 reduce 出 max，再 per-row 算 `1/scale` 后逐行 `asc_mul_scalar`。

## 要点

### 机理与适用逻辑

保留“局部归约→寄存器 lane 0→寄存器广播→批量运算”的数据流，不把归约结果取回 Scalar 再写回 UB。2201 与 3510 使用不同原型；后者可用 `asc_duplicate` 广播 lane 0。

### 实施改法

DAV_3510 float VF 内，values 为有效向量，mask 对应有效通道：

```cpp
vector_float sumReg;
vector_float broadcastReg;
asc_reduce_sum(sumReg, values, mask);
asc_duplicate(broadcastReg, sumReg, mask);
```

supported_dtypes（此片段）: `float`。`asc_duplicate_scalar` 不接收矢量寄存器；不要将它误用作 lane 0 广播。来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_reduce/asc_reduce_sum.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_broadcast/asc_duplicate.md`。

## 验证与边界

### 观测与验收

msprof `aiv_time` + SCALAR/SCALARLDST 泳道占用：消除 per-row V_S/S_V 同步后标量泳道显著变空、VECTOR 流水连续。**待实测**（预期：行数越多、原 round-trip 越密，收益越大）。

### 停止规则与边界

- 归约类型按源→目的组合核实，不能默认直接支持 bf16。
- lane 0 广播与标量立即数广播分开选择。
- 对齐、尾块及容量服从实际 load/store 原型，不泛化成所有 buffer 64B 对齐。
- 降位宽需证明值域与精度，不能仅凭吞吐推导。

## 来源与关联

- 原始技术参考：[`vec-04-scalar-roundtrip-vectorize.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/vec-04-scalar-roundtrip-vectorize.md)（自单核流水优化技术库沉淀为独立知识卡，CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](../../implementation/compute/scalar-loops-vector-ops.md)。
