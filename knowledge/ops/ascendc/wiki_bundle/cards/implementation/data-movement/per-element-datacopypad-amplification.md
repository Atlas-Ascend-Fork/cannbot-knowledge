---
title: 逐元素 DataCopyPad 把搬运放大 25 到 64 倍：先数指令再合并短传
summary: 带宽利用率远低于目标时先查搬运粒度。逐元素 DataCopyPad 每条指令搬约 133B 只取 2B 有效数据，STRIDED 场景实测放大 25.6 到 64 倍。用 Memory.csv 的主存读写量、MTE2 指令数与输出元素数 1 比 1、Avg transfer 三个探针判别；带归约语义的间隔提取改成 UB 内 BlockReduceMax 加连续 DataCopy。
use_when:
  - msprof 的 GM_to_UB_bw_usage_rate 只有百分之几，手动聚合带宽也远低于目标
  - Memory.csv 里主存读写总量是理论搬运字节的几十倍
  - attention 或归一化里按 8/16 间隔从 UB 提取 max 写 GM，MTE3 全是 4B 短传
platforms: [950, a2]
exec_model: [simd]
scope: [kernel]
tags: [domain/data-movement, symptom/perf-regression, mechanism/dma-alignment, mechanism/bandwidth-bound, technique/ab-compare, technique/batch-copy, api/DataCopyPad, api/DataCopyExtParams, api/BlockReduceMax, api/DataCopy, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/per_element_datacopypad_amplification_diagnosis.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p55_block_reduce_max_optimization.md
---

# 逐元素 DataCopyPad 把搬运放大 25 到 64 倍：先数指令再合并短传

## 适用条件

- 判别部分在 950（Ascend950PR，56 VectorCore）、CANN 9.1.0 上用 msprof 单算子采集实测，适用于 strided slice、gather 类按索引或步长逐元素搬运的 kernel。放大倍数绑定 fp16 与 stride 2、-1 的用例，换 dtype 或步长按"最小搬运粒度除以每元素有效字节"重算。
- 修复部分的 BlockReduceMax 写法在 A2（910B）上验证，适用于 attention、归一化里按固定间隔 8 或 16 从 UB 提取 max、min、sum 并写 GM 的循环；归约 API 只直接支持 half 和 float。
- 不覆盖 Cube 与 MIX 路线、通信搬运；"取第 1 个元素"的纯下采样不适用归约改写，见要点中的排除表。

## 要点

**三个探针判别放大。** 触发信号是带宽利用率远低于目标（GM_to_UB_bw_usage_rate 低于 2%，或手动聚合低于 20%），且 STRIDED 场景比 CONTIGUOUS 场景差一个数量级：

1. 放大倍数 = Memory.csv 主存读 KB 加主存写 KB，除以理论搬运字节（读输入一遍加写输出一遍）。
2. PipeUtilization.csv 的 MTE2 指令数对照输出元素数，两者 1 比 1 即逐元素搬运。
3. Avg MTE2 transfer 每指令约 0.13KB，而单个元素只有 2B（fp16）。

实测数字：strided 正步长场景（[1024,1024] fp16，strides=[2,2]，输出 [512,512]）理论 2.5MB、实测约 64MB，放大 25.6 倍，MTE2 指令 262312 条对输出元素 262144 个；全逆序场景（[1048576] fp16，strides=[-1]）理论 4MB、实测 256MB，放大 64 倍，MTE2 指令 1048744 条。连续对照场景理论 4MB、实测 4.03MB，Avg transfer 1.67KB。STRIDED 两场景的聚合带宽只有连续场景的约 0.25 倍。

机制：搬运硬件最小粒度是 32B 对齐块，每条指令实际搬约 133B，有效数据率约 1.5%，读侧与写侧同时放大。写代码前先按"最小搬运粒度除以每元素有效字节"估算放大上界，再选搬运形态，不写逐元素 DataCopyPad 循环。

**别只看 bw_usage_rate。** 放大型低带宽（本卡）与串行型低带宽（读写无流水重叠，mte2、mte3 wait 双高）的优化方向完全不同，用搬运总量与指令数区分两者。

**间隔提取改 UB 内归约。** stride 模式的 DataCopyPad 语义是 max、min 或 sum 时，改成 UB 内按 block 归约、再一次连续 DataCopy 写 GM，消除跨 block 的 stride 传输和 scalar 地址计算：

```cpp
// 改造前：DataCopyExtParams 填 blockCount=16、blockLen=4B 的短传
// 改造后：每 8 个 fp32 归约出 1 个结果，连续存放
int32_t repeatTime   = (dealRowCount * 8) / 64;  // 每 repeat 处理 64 个 fp32
int32_t srcRepStride = 64 / 8;                   // 每 repeat 跨 8 个 32B block
BlockReduceMax<float>(tmp, tmp, repeatTime, 64, 1, 1, srcRepStride);
pipe_barrier(PIPE_V);
Cast(nInt32Out, tmp, RoundMode::CAST_ROUND, dealRowCount);
DataCopy(nUpdateGm[offset], nInt32Out, dealRowCount);
```

- repeatTime 等于总源元素数除以每 repeat 的 mask（fp32 用 64，fp16 用 128），必须落在 1 到 255，超出拆多次调用。
- srcRepStride 是每 repeat 跨越的 32B block 数；dst 与 src 相同时原地归约，新增 UB 使用为 0。
- BlockReduce 之后同流水读结果，中间必须有 `pipe_barrier(PIPE_V)`，漏掉会出现归约未完成就 Cast 的错值。

**排除表。**

| 情形 | 处理 |
| --- | --- |
| 语义是"取第 1 个元素"（纯下采样） | 不能换 BlockReduceMax，它会取块内最大值；用 Copy 或 Adds 配 stride 实现下采样 |
| dtype 是 int8、int32、bfloat16 | 先 Cast 到 float，收益要减去 Cast 开销，小块可能得不偿失 |
| 每块元素数不在 2、4、8、16、32、64 中 | 归约 mask 对不齐，先 Rearrange |
| 源数据在 GM | UB 内归约依赖不上，这套改写不适用 |
| blockCount 小于 4 | repeat 开销占主导，可能反而变慢；退回 stride 模式或合并多次归约为一次大归约 |

**不带归约语义的 stride 读。** 改成按行批量读间隔数据（预期 MTE2 指令数降约百倍），逆序场景把逆序切成正向连续段搬运。这两条只是方向建议，收益未实测。

## 验证与边界

- 放大判别在 950、CANN 9.1.0 三场景实测，同机同日成对采集对比；25.6 倍与 64 倍绑定 fp16 加 stride 2、-1，fp16 stride=2 时相邻元素间隔 4B，读侧 16 倍、写侧 64 倍，混合 25.6 倍。
- "每条指令约 133B"是对 Avg transfer 观测值的解释，精确构成未在硬件文档核实；实施批量搬运后应复测放大倍数验证该机制。
- 放大倍数的口径假设理论搬运量等于读输入一遍加写输出一遍；算法本身要多遍读取时口径相应调整。
- BlockReduceMax 改写的实测在 A2；repeat 上限 255、dtype 支持 half 与 float 属 API 契约口径。
- fp16 归约的块内累积顺序可能与原 DataCopyPad 预读顺序不同，精度比对在阈值边缘飘移时，先 Cast 到 fp32 归约再转回。
- 带步长批量搬运与逆序分段连续化是未实施建议，不能当作已验证收益引用。

## 来源与关联

- 来源：per_element_datacopypad_amplification_diagnosis.md（`ops/ascendc/runbooks/performance/`），支持三探针判别、放大倍数实测与坏实践。p55_block_reduce_max_optimization.md（`contrib/ascendc/runbooks/performance/`），支持 BlockReduceMax 改写模板、约束与排除规则。
- 随机 gather 的逐元素 DMA 开销与 SIMT 直访的替代见 [随机 gather 改 SIMT 直访 GM](../../optimization/memory-and-cache/random-gather-simt-gm.md)。
- 多行归约一次描述的写法见 [多行独立归约用带 repeat 和行步距的归约指令一次描述](../compute/multi-row-strided-reduce-repeat.md)。
- 流水占比高不等于瓶颈的判别见 [流水占比高不代表瓶颈](../../optimization/profiling/pipe-ratio-not-bottleneck.md)。
