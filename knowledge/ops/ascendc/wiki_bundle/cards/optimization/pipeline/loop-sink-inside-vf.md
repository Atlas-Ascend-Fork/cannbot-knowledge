---
title: "外层标量循环下沉进 RegBase VF 合并固定 Setup 开销"
summary: "在 DAV_3510 上，避免在 VF 外部用标量循环按单行反复启停同一 VF 导致掩码与常量初始化反复执行；将外层迭代下沉进 VF 内部由 dimA 形参承接，把固定 setup 移出循环仅执行一次。"
use_when:
  - "Ascend 950 上 host 或外层 kernel 用标量循环逐行反复调用同一 VF（每次仅处理一行）"
  - "trace 显示 VF 频繁启停且 vbr、vdup、mask 生成与常量装载等 setup 微指令周期性重复"
platforms: [950]
exec_model: [regbase]
scope: [kernel]
tags: [domain/compute-regbase, mechanism/launch-overhead, mechanism/vf-context]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/vec-09-loop-sink-into-vf.md"
---

# 外层标量循环下沉进 RegBase VF 合并固定 Setup 开销

## 适用条件

- **适用代际**：arch35（A5 / DAV_3510）独占；该做法依赖 RegBase / Reg C API / VF，不用于 arch22 实现。
- **适用 bound**：VEC / Scalar

- 调用方在 VF **外**用标量 `for` 多次调用同一 VF、每次只处理一行（`dimA=1`）。
- trace 上 VF 段被**反复启停**、相同 setup 微指令（`vbr`/`vdup`/mask 创建/常量寄存器初始化）周期性重复（属「头开销大」：Setup 阶段占比高）。

## 要点

### 机理与适用逻辑

把外层 `for` 折进 VF，用 `dimA` 形参在 VF 内承接（`for (a < dimA)`），mask / 常量寄存器等固定 setup 移到内层循环外**只做一次**，消除 N 次进出 VF 与 N 次重复 setup。

### 实施改法

在原有 `__simd_vf__` 入口增加行数、行 stride 参数，将逐行计算的循环移到 VF 内；调用侧在 VF 外用 `asc_vf_call` 传入批量参数。仅将跨行不变的常量寄存器和 full mask 初始化移到循环外。每行的 remaining 计数与尾块 mask 必须重建，不能复用已经消耗的 mask 计数器。

这里描述结构变换，不提供未定义 VF 的伪调用。调用约束见 `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/vf_call/asc_vf_call.md`；可编译计算主体参考 [vec-07](../compute-efficiency/hardware-tree-low-latency-reduce.md)。

## 验证与边界

### 观测与验收

msprof `aiv_time` + Setup 阶段占比：下沉后 setup 从 N 次降到 1 次、VF 不再反复启停。**待实测**（预期：行数越多、单行越短，摊薄启动开销收益越大）。

### 停止规则与边界

- 仅当**跨 a 的 setup 确实可复用、各 a 之间无数据依赖**时成立。
- 若 VF 内 setup 必须随 a 变化、或 `dimA` 批量撑爆寄存器 / 撑长 VF 体（指令 cache、寄存器压力），则不宜下沉。
- 尾段单次 lane < 32 的短向量不值得起 VF（VF 启动有固定开销）。

## 来源与关联

- 原始技术参考：[`vec-09-loop-sink-into-vf.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/vec-09-loop-sink-into-vf.md)（自单核流水优化技术库沉淀为独立知识卡，CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](kernel-entry-fixed-overhead.md)。
