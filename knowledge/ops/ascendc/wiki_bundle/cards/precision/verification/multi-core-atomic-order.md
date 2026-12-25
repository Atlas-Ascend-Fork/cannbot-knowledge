---
title: "多核 Atomic 浮点累加顺序非结合性导致的微小非确定偏差鉴别"
summary: "多核通过 atomicAdd 向同一 GM 地址累加时因完成顺序不确定与浮点加法非结合律会产生机器精度量级的微小波动；先强制单核验证隔离，再按业务确定性要求决定接受容差、两段式归约或改按目标分区。"
use_when:
  - "单核 shape 精度完全一致，多核 shape 出现接近机器精度量级的微小误差且多次运行结果略有波动"
  - "跨核全局归约或直方图类算子使用原子累加后需要鉴别是固有非结合性波动还是内存竞争 bug"
platforms: [a2, a3, 950]
exec_model: [simd, simt, regbase]
scope: [kernel, cross-core]
tags: [domain/precision, domain/synchronization, symptom/nondeterministic, mechanism/accumulator-precision, technique/probe]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/debug/asc-harness-debug-diagnose-precision/patterns/multi-core-atomic-order.md"
---

# 多核 Atomic 浮点累加顺序非结合性导致的微小非确定偏差鉴别

## 适用条件

# 多核 atomic 累加顺序

### 形态指纹

- 小误差（接近机器精度量级）且**多次运行结果有微小差异**。
- 单核 shape（block_dim=1 能放下）不复现，多核才出现。
- 多发于：需要跨核归约的算子（sum/mean/max 的全局归约、直方图类）。

## 要点

### 根因机理

多核用 atomicAdd 往同一 GM 地址累加时，各核完成顺序不确定，浮点加法不满足结合律，累加顺序不同 → 结果有微小差异。这属于**实现机制带来的固有不确定性**，不一定是 bug，但要与真 bug 区分。

### 修复 pattern

按需求选一档：

```cpp
// 方案 A：可重复性优先 —— 两阶段归约：各核先写各自区域，最后单核串行归约
// （消除 atomic 顺序不确定性）

// 方案 B：精度优先 —— 累加器升 fp32（甚至 fp64）做 atomicAdd，最后再降精度

// 方案 C：容忍不确定性 —— 与需求方确认后放宽容差，并在算子文档中注明
```

注意：方案 C 必须显式确认，不能默默放宽。

### 反例（像但不是）

- 误差不小（远超机器精度量级）→ 是真 bug，不是顺序问题。
- 单核也不一致 → 查 uninitialized-memory。

### 确定性分级处置策略

确认误差源于多核原子浮点累加的非结合性后，按任务验收口径分级决策：若业务规范允许机器精度量级的非确定性波动且误差完全落在官方容差内，直接记录该固有行为并维持原子直写；若下游要求严格逐位确定性（bitwise determinism），则改用按核独立写入 workspace 部分和再由单核按固定次序归约的两段式方案，或改按目标输出分区切核使每个输出位置仅由唯一核心写入。

## 验证与边界

### 验证方法

1. 强制单核（block_dim=1）跑：误差/波动消失 → 确认与多核归约有关。
2. 连续跑 5 次，比较差值量级：在 1e-6（fp32）/1e-3（fp16）量级 → 顺序误差特征。
3. 把 atomicAdd 临时改为单核串行归约：完全一致 → 确认。

## 来源与关联

- 原始参考：[`multi-core-atomic-order.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/debug/asc-harness-debug-diagnose-precision/patterns/multi-core-atomic-order.md)（CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](determinism-bitwise-equivalence.md)。
