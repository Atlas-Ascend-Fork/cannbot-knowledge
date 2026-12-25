---
title: "SIMT 线程步进排布与写侧散写冲突的策略选型指南"
summary: "编写 SIMT kernel 时优先采用全网格 grid-stride 步进，遇到多写者散写同址冲突按目标 dtype 原子能力、索引重复度与确定性要求在原子直写、升位宽三段式、排序归并单写与目标分区四条路线间选型。"
use_when:
  - "在 Ascend 950 上实现 Scatter、IndexAdd、Hash 插入或数据依赖迭代的 SIMT VF 核函数"
  - "多线程或多核向同一输出地址写入出现偶发丢更新、非确定精度漂移或原子严重串行化"
  - "选择全网格 grid-stride 还是核内分块线程步进，以及 32 位与 64 位索引位宽切换"
platforms: [950]
exec_model: [simt]
scope: [kernel]
tags: [domain/compute-simt, domain/synchronization, mechanism/cross-iteration-race, technique/guard-check]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/1957a528696c71f2c77d4815426626722b2024f2/modules/skills/design/asc-harness-design-plan-simt-kernel/SKILL.md"
  - "https://gitcode.com/ascendc-agent/workbench/blob/1957a528696c71f2c77d4815426626722b2024f2/modules/skills/design/asc-harness-design-plan-simt-kernel/references/random-access-patterns.md"
---

# SIMT 线程步进排布与写侧散写冲突的策略选型指南

## 适用条件

适用于 Ascend 950（DAV_3510）上已确认走 SIMT 路线的 Device Kernel 编写。调用前应已从 Host 侧拿到分核块数、每块线程数与 `LAUNCH_BOUND` 上限，并通过接口索引核对目标 SDK 支持的 SIMT 原子与内置索引原语。

## 要点

1. **线程排布两类范式与位宽保护**：
   - 全网格 grid-stride：以 `blockIdx * blockDim + threadIdx` 为起点、`gridDim * blockDim` 为步长循环覆盖全量元素，天然适应任意输入长度且代码简洁；
   - 核内分块 + 线程步进：当各核需要围绕私有 UB 块协作或做非连续打包时，先按核切分数据区间，再在核内由线程跨步处理。索引总元素数可能超过 `UINT32_MAX` 时，将索引类型模板化为 `ADDR_T`（32/64 位自适应），避免乘法溢出回绕。
2. **写侧散写的首要目标是减少同址写次数，而非微调单次写指令**。多个线程或核并发写同一目标地址时，无原子保护必然产生数据竞争并丢失更新；即便加上原子操作，高重复度索引仍会在目标地址上排队导致严重串行化。
3. **四条写侧策略决策矩阵**：
   - **原子直写**：仅当目标 dtype 具备硬件原生原子指令、任务不要求逐位确定性且索引冲突重复度低时选用；
   - **Workspace 升位宽三段式**：目标 dtype 无原生原子指令或低精度直接累加误差大时，在 workspace 上升位宽（如 FP16/BF16 转 FP32）完成原子累加，最后独立一步转回目标类型；
   - **排序归并单写**：任务强制要求确定性结果，或热点索引重复度高时，先按目标索引分组/排序并在组内归约，保证每个唯一目标地址只由单一写者写出一次，彻底消除原子排队与顺序抖动；
   - **按目标分区**：将输出地址空间互斥划分给不同核或槽位，使跨核零同址写入；核内可叠加分层归约（先在私有 UB 聚合，再整块汇总至 GM）进一步压缩全局原子频次。
4. **SIMT 与 SIMD 边界**：单次数据依赖条件选择（如 `Select` 掩码）用 SIMD 即可高效表达；只有离散不规则访存或循环轮数随元素值变化的迭代（如位扫描、收敛循环）才优先选用 SIMT。

## 验证与边界

验证散写正确性时必须构造高冲突重复索引（如多源命中同一目标槽位）、单元素及跨核边界用例，并连续重复运行 3 至 5 次核对稳定性与确定性。切勿在未确认原子指令对目标 dtype 支持情况时直接裸写并发更新。

## 来源与关联

- 来源文档：`SKILL.md`（https://gitcode.com/ascendc-agent/workbench/blob/1957a528696c71f2c77d4815426626722b2024f2/modules/skills/design/asc-harness-design-plan-simt-kernel/SKILL.md）与 `random-access-patterns.md`（https://gitcode.com/ascendc-agent/workbench/blob/1957a528696c71f2c77d4815426626722b2024f2/modules/skills/design/asc-harness-design-plan-simt-kernel/references/random-access-patterns.md）。
- 读侧 128B 扇区放大机理与 UB 中转判据见 [SIMT 细粒度随机访存的 128B Data Cache 扇区读放大机理与选型边界](../../design/simt-programming/dcache-128b-sector-amplification.md)。
