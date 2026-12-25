---
title: "单核 Ping-Pong 双缓冲预取下一 Tile 实现搬运计算重叠"
summary: "当每轮计算前都在等待 MTE2 搬运就绪、搬运与计算时间线首尾串行时，分配两套物理缓冲轮换所有权，在计算当前 tile 期间提前发射下一 tile 搬入以掩盖稳态访存时延。"
use_when:
  - "msprof 时间线显示 MTE2 搬入与 Vector/Cube 计算严格串行，几乎没有重叠窗口"
  - "连续 tile 间无数据依赖且片上 UB/L1 足以容纳两份输入缓冲的容量预算"
platforms: [a2, a3, 950]
exec_model: [simd, regbase, cube]
scope: [kernel]
tags: [domain/synchronization, domain/data-movement, mechanism/double-buffer, technique/explicit-sync]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/mem-02-ping-pong-prefetch.md"
---

# 单核 Ping-Pong 双缓冲预取下一 Tile 实现搬运计算重叠

## 适用条件

- **适用代际**：通用方法（arch22 / arch35）；具体 API、指标和阈值按目标核验，示例或实测仅代表所标平台。
- **适用 bound**：访存 / 流水

- 每轮都在计算前等待 `MTE2` 或 L1 buffer 就绪，计算和 copy 时间线首尾相接而很少重叠。
- 连续 tile 之间没有数据依赖，且当前 tile 计算期间不会再写下一 tile 的目标 buffer。
- 单 buffer 的 tile 已能让计算和搬运各自达到合理粒度，UB/L1 仍容得下第二份输入。

## 要点

### 机理与适用逻辑

第一块预热后，tile `t` 的计算与 tile `t+1` 的搬入可并行。两个物理 buffer 轮换所有权：copy 只写“空闲”的 buffer，compute 只读“已就绪”的 buffer。关键不在多开一个 buffer，而在把下一轮的 copy 发射提到当前轮 compute 之前，并严格维护 MTE 与消费方的事件配对。

### 实施改法

Tiling 侧同时验证 `2 * inputTileBytes + workspaceBytes + outputTileBytes`。若以 queue 实现，`预留地址与容量` 的深度和 host UB 预算必须使用同一份 `bufferNum`，不能只改 kernel。

### 实施核对清单

1. 在目标芯片与 CANN 版本上通过接口查询确认所选 C API 的原型、对齐要求与同步约束，不跨代际套用 RegBase/VF 写法。
2. 保持 Host Tiling 侧的缓冲容量预算、对齐粒度、循环次数与 Device Kernel 侧消费逻辑严格一致，防止单侧改动引发越界或性能回退。
3. 每次只改变单一优化变量，保留基线对照输入与精度校验记录，便于在收益不达预期时快速回滚。

## 验证与边界

### 观测与验收

用 msprof 时间线检查稳态区间：`MTE2` 应覆盖 Vector/Cube 的一部分而非整体串行。比较 `aiv_time` 与 MTE 等待空洞；首尾 prologue/epilogue 不应被误当作无法消除的稳态开销。

### 停止规则与边界

- tile 太小、copy 比 compute 长很多或反之时，双缓冲未必抵消额外 UB/L1 占用；先用单 buffer 基线测量。
- 最后一轮不能预取不存在的 tile；复用 buffer 前必须等原消费者完成，事件类型和 event ID 必须成对。
- 不要把仍需被当前计算读取的数据覆盖到 next buffer；跨阶段共享临时结果时先做 mem-04 的生命周期分析。
- 内存预算不足时减 tile 或回退单缓冲，不可为了开双缓冲挤掉对齐/padding 所需空间。

## 来源与关联

- 原始技术参考：[`mem-02-ping-pong-prefetch.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/mem-02-ping-pong-prefetch.md)（自单核流水优化技术库沉淀为独立知识卡，CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](pipeline-overlap-sync-cost.md)。
