---
title: "循环不变量广播一次装载与小行 VL Merge 多行合算"
summary: "在 DAV_3510 的 RegBase VF 中，将循环不变量通过 asc_loadalign_brc_datablock 提到循环外一次广播复用，并在单行长度远小于 VL 时把多行紧凑打包进同一向量寄存器并发计算以拉升 lane 利用率。"
use_when:
  - "VF 循环内反复从 UB 装载相同的 mean、rstd、gamma 等轴向不变量导致载入繁忙"
  - "单行元素数远小于一拍向量宽度 VL，小 mask 发射导致有效计算 lane 利用率过低"
platforms: [950]
exec_model: [regbase]
scope: [kernel]
tags: [domain/compute-regbase, domain/compute-vector, mechanism/repeat-mask, technique/regtensor-chain, api/asc_loadalign_brc_datablock]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/vec-06-broadcast-once-vl-merge.md"
---

# 循环不变量广播一次装载与小行 VL Merge 多行合算

## 适用条件

- **适用代际**：arch35（A5 / DAV_3510）独占；该做法依赖 RegBase / Reg C API / VF，不用于 arch22 实现。
- **适用 bound**：VEC / 访存

- MTE2（载入）占满、循环内**反复 load 同一段 a 轴常量**（mean/rstd/gamma…）。
- 单行元素数远小于一拍 lane 数（小 A），寄存器利用率低；或归约维 R ≪ 一拍 lane、`局部最大值与 partial 合并/局部求和与 partial 合并` 按小 mask（宽度 ≪ VL）反复发射——一拍只点亮几条 lane（lane 利用率低、VECTOR 指令数偏高）。

## 要点

### 机理与适用逻辑

循环不变量的 32B 源块可在 VF 循环外用 `asc_loadalign_brc_datablock` 一次装入，再在循环内复用。多行打包是算子数据布局，不是单个 C API 的自动行为；蝶式重排必须证明逐级位置与行边界。

### 实施改法

DAV_3510，输入 blockPtr 为 32B 对齐且至少 8 个 float 的 UB 块；在同一 VF 的循环外：

```cpp
vector_float blockReg;
asc_loadalign_brc_datablock(blockReg, blockPtr);
```

该接口把 8 个 float 的 DataBlock 重复到整个 vector_float，不是把一个 float 填满寄存器；后者用 `asc_loadalign_brc_elem`。示例 supported_dtypes: `float`。打包索引与归约边界自行规划，不能用整寄存器 reduce_sum 代替多行独立归约。来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/load/asc_loadalign_brc_datablock.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/load/asc_loadalign_brc_elem.md`。

## 验证与边界

### 观测与验收

msprof `aiv_time` + MTE2 泳道 / lane 利用率：广播一次消除重复 load、pack 多行提升 lane 利用率。**待实测**（预期：小 A / R≪VL 形状收益最大）。

### 停止规则与边界

- packed layout 要求 UB 内数据已按 `aFactorAlign_` 对齐连续摆放，装载阶段需保证该布局。
- 该策略常需**同时放宽 host tiling 的 dispatch 阈值**，让"小 A"形状真正走到这个 kernel 分支，否则改了 kernel 也接不到流量（属 tiling 联动，见 `../../tiling/`）。
- 只对"a 轴常量跨行共享"成立；逐行变化的数据不能广播复用。
- pack 多行 + 蝶式归约需 **R 为 2 的幂**（蝶式级数 = log2(R)）；数据须紧凑连续（`R*R`），buffer/CopyIn/CopyOut 须成套改；尾段用 `act=dim0*R` 收窄 mask，勿越界。

## 来源与关联

- 原始技术参考：[`vec-06-broadcast-once-vl-merge.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/vec-06-broadcast-once-vl-merge.md)（自单核流水优化技术库沉淀为独立知识卡，CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](register-direct-eliminate-staging.md)。
