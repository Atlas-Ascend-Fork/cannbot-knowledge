---
title: SIMD 还是 SIMT：拆开寻址层与数据层再选，散写原子与小块组内计算选 SIMT
summary: 选型的核心规则是默认 SIMD，除非散写原子或两端都不规则。间接寻址要拆成寻址层与数据层：地址间接但数据连续时，SIMD 的批量搬运实测快 2 到 7 倍。SIMT 模式下 GM 访问只走 VEC 流水，MTE 引擎不参与，四流水并行不可达。选型只是假设，必须同卡同条件 A/B 复核。
use_when:
  - 算子含 arr[index[i]] 类间接寻址，在纠结用 SIMT 还是 SIMD
  - scatter 写需要对随机 GM 地址做原子累加
  - SIMT kernel 的 profiling 显示 vec 流水接近打满而 mte2 几乎为零
  - 逐元素变 shift 或分支让 SIMD 写出成串的 Compare 加 Select
platforms: [950]
exec_model: [simd, simt]
scope: [kernel]
tags: [domain/compute-simt, domain/compute-vector, mechanism/platform-capability, mechanism/bandwidth-bound, technique/ab-compare, api/LAUNCH_BOUND, api/SetAtomicAdd, api/GetThreadIdx, api/VF_CALL, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ol_150_simt_l3_programming_model.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/p_p9_simd_vs_simt_selection.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/concepts/simt_vs_simd_decision.md
---

# SIMD 还是 SIMT：拆开寻址层与数据层再选，散写原子与小块组内计算选 SIMT

## 适用条件

- Ascend 950（A5）上 Scatter、Gather、量化、逐元素类 kernel 的执行模型选型。SIMD 与 SIMT 的对比结论在 Ascend950PR 上经稀疏 Gather 前向与 MXFP4 量化两类算子实测，msprof 证据来自同一批调优。
- SIMT 是 950 新增的执行模式，A3 上没有 SIMT，本卡的选型表对 A3 只剩 SIMD 一侧。
- 不覆盖 MIX 中 Cube 侧的写法；决策树假设单 kernel 单执行模型，混合编排时按数据流分段选。

## 要点

**先查表再走决策树。** 常见特征对应的选型与依据如下，倍数都是 950 实测值。

| 算子特征 | 选型 | 依据 |
| --- | --- | --- |
| atomicAdd 或 scatter 写随机地址 | SIMT | SIMD 的 SetAtomicAdd 要求对齐且功能受限 |
| 地址间接、数据连续（间接读加权求和） | SIMD | 标量算地址，DataCopy 批量搬数据层，比 SIMT 散读快 2 到 7 倍 |
| 散读加散写混合，两端都不规则 | SIMT | SIMD 无法编排两端不规则访问 |
| 连续读加纯向量计算（Add/Muls/Cast） | SIMD | MTE2/VEC 流水重叠，快 1.6 到 2.3 倍 |
| 组内共享参数且 group 小于 256 | SIMT | SIMD 逐 group 循环串行；group=32 实测慢 6 倍 |
| group 大于等于 256 | SIMD | 逐 group 循环开销可摊 |
| 逐元素异构操作（变 shift、分支） | SIMT | 实测快 6 到 20 倍 |
| 批量搬运加简单计算 | SIMD | MTE2 DMA 带宽远高于线程级缓存访问 |

**间接寻址必须拆成两层判断，旧规则已废弃。** "间接寻址就选 SIMT"这条旧规则被 msprof 证据推翻：寻址层（选哪一行）与数据层（那一行本身是否连续）要分开。数据层连续时（如每个 token 读不同的 expert，但 expert 行是连续内存），SIMD 用 MTE2 批量搬运行数据、标量侧只算地址，比 SIMT 线程逐元素散读快 2 到 7 倍；只有两端都不规则时才归 SIMT。index 有序时可先排序复用，减少放大。

**SIMT 的硬件边界决定了它的收益天花板。** SIMT 模式下 GM 访问只走 VEC 流水的 load/store 单元，MTE2/MTE3 引擎不参与，四流水并行不可达，这是硬件限制而非代码问题。msprof 特征：SIMT kernel 的 vec 占用 0.95 以上而 mte2 接近 0；SIMD 可同时跑 vec、scl、mte2、mte3（各 30% 到 90%）。

**SIMT 写法三要素。** kernel 函数用 `__simt_vf__` 加 `LAUNCH_BOUND(线程数)` 声明，编译器据此分配寄存器，950 参考实现用 2048；线程索引用 `Simt::GetThreadIdx()` 与 `Simt::GetThreadNum()` 组成 grid-stride 循环，覆盖任意元素数；启动用 `Simt::VF_CALL`，硬件最多起 LAUNCH_BOUND 个线程。函数体内直接用 `__gm__` 裸指针访问 GM，LocalTensor 与 RegTensor 概念都不适用。数据量明显大于线程数才值得用 SIMT；线程内同地址访问硬件保证程序序。

**精度红线：快但精度降级的 SIMD 路径直接出局。** 把逐 group 操作改成 tile-wide 以迁就 SIMD 会改变 group 精度语义：某量化 spec 要求每 32 个元素共享一个指数，改成 1024 元素共享是精度错误；同族改写在 A3 上也确认出精度问题。tile-wide 近似版实测快 1.08 倍，仍不可用于生产；确需近似必须标注并提供精确版本。

**验证纪律。** 选型只是假设：同 NPU 同 session 做 A/B benchmark 才能确认；SIMD 比 SIMT 慢就直接用 SIMT，不再继续投入 SIMD 变体。

## 验证与边界

- 2 到 7 倍（间接读数据连续）、1.6 到 2.3 倍（流水重叠）、6 倍（group=32）、6 到 20 倍（逐元素异构）、1.08 倍（tile-wide 反例）均为 Ascend950PR 实测；其中"快但精度不符"的对照组按原记录保留为反例。
- 各倍数绑定特定 shape 与算子族，换 workload 重测；决策树里的 group 阈值 256 与线程上限 2048 来自参考实现的实验口径，不是硬规格。
- A3 无 SIMT 来自平台能力记录；"数据层连续选 SIMD"的推导经 msprof 的流水占用数据支撑（SIMT 侧 mte2 接近 0），尚未跨更多算子族复验。
- 纯位操作、reinterpret 类计算两者皆可，按并行度另测，不在本表结论内。

## 来源与关联

- 来源：simt_vs_simd_decision.md（`ops/ascendc/concepts/`），支持速查表、完整决策树、精度红线与四个实测案例；p_p9_simd_vs_simt_selection.md（`ops/ascendc/optimizations/`），支持寻址层与数据层的区分、旧规则废弃的 msprof 证据与验证纪律；ol_150_simt_l3_programming_model.md（同目录），支持 SIMT 写法三要素与适用条件。
- 随机 gather 的逐元素 DMA 开销与 SIMT 直访 GM 的取舍见 [随机 gather 用 SIMT 直访 GM](../../optimization/memory-and-cache/random-gather-simt-gm.md)。
- SIMT 访存合并与寄存器配额见 [SIMT 访存合并与寄存器预算](../../optimization/compute-efficiency/simt-coalescing-register-budget.md)。
- SIMD 侧向量指令的吞吐差异见 [向量指令吞吐分级](../../optimization/compute-efficiency/vec-instruction-throughput-tiers.md)。
