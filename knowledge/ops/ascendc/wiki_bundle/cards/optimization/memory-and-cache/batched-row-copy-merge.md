---
title: "按 UB 预算批量合并相邻行搬运与队列以降低发射同步开销"
summary: "针对循环内按单行或单张量频繁发起小粒度 DMA 与同步的问题，在 UB 容量预算内将生命周期一致且规则排布的相邻行合并为单次批量搬运和单一队列，减少发射与等待开销。"
use_when:
  - "trace 中出现大量碎片化小块搬运与密集短生命周期队列，MTE 利用率低但同步耗时高"
  - "相邻多行在 GM 上连续或规则跨步排布，且下游在同一计算阶段联合消费"
platforms: [a2, a3, 950]
exec_model: [simd, regbase]
scope: [kernel]
tags: [domain/data-movement, domain/memory-layout, mechanism/sync-overhead, technique/batch-copy]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/mem-03-batched-row-copy.md"
---

# 按 UB 预算批量合并相邻行搬运与队列以降低发射同步开销

## 适用条件

- **适用代际**：通用方法（arch22 / arch35）；具体 API、指标和阈值按目标核验，示例或实测仅代表所标平台。
- **适用 bound**：访存 / MTE

- 循环中反复按单行或单个逻辑张量搬入/写出，而相邻行在 GM 上规则排布，且下游会在同一阶段消费。
- trace 有密集的小 `按方向选择补齐搬运 C API`/高维补齐搬运、多个短生命周期 queue；MTE 利用率不高但指令与同步开销明显。
- 输入行完整落入 UB 后可连续处理，或多个输出可在 UB 累积后一次写回。

## 要点

### 机理与适用逻辑

批量化先减少传输描述符和同步次数，再让 MTE 处理更长的连续块。合并队列将成对数据放在一个已对齐的物理 buffer 的不同 offset，使用一次 Alloc/生产者完成通知/消费者就绪等待 管理；它只改变物理布局，不改变两个逻辑张量各自的计算语义。批量大小、queue 深度和留给索引/临时量的空间必须共同由 tiling 求解。

### 实施改法

可以按 `rowsPerCopy * rowBytes`、索引/scale 临时区、输出区和 `bufferNum` 反推最大 batch；当整行能装入 UB 时再提高 buffer 深度。输出批量也要设置字节上限，避免一次过大 copy 让 UB 常驻数据失去空间。

### 实施核对清单

1. 在目标芯片与 CANN 版本上通过接口查询确认所选 C API 的原型、对齐要求与同步约束，不跨代际套用 RegBase/VF 写法。
2. 保持 Host Tiling 侧的缓冲容量预算、对齐粒度、循环次数与 Device Kernel 侧消费逻辑严格一致，防止单侧改动引发越界或性能回退。
3. 每次只改变单一优化变量，保留基线对照输入与精度校验记录，便于在收益不达预期时快速回滚。

## 验证与边界

### 观测与验收

比较 MTE copy 次数、queue 操作次数和 `aiv_time`。重点观察小行、多行重复和成对结果场景；若行宽过小或行间不连续，应保留单行/通用搬运路径。

### 停止规则与边界

- 合并的逻辑张量必须生命周期一致，且每段 offset、长度和对齐由同一份 host/kernel 布局计算；不能为了合并而让一方覆盖另一方。
- `按方向选择补齐搬运 C API` 的 `srcStride`、`dstStride` 分别按 GM 与 UB 的物理 pitch 推导，勿把 element 数和 byte 数混用。
- queue 深度增大时，host UB 可用空间也要同步扣减；空间不足、tail 很碎或行间无连续性时退回单行路径。
- 不能把“读一次多行”误用到后续不会消费的行；无效搬运会抵消收益。

## 来源与关联

- 原始技术参考：[`mem-03-batched-row-copy.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/mem-03-batched-row-copy.md)（自单核流水优化技术库沉淀为独立知识卡，CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](descriptor-merge-32b-padding.md)。
