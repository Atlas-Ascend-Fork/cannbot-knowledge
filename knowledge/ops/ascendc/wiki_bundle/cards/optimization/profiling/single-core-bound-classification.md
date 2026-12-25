---
title: 单核层瓶颈判定：pipe 占比阈值与 MTE 搬运的真假 bound
summary: 读 msprof 的 PipeUtilization.csv 做单核层判定：某 pipe 均值超 80%（或超 70% 且主导）即判该 pipe 瓶颈；MTE2 命中后必须先分真假 bound：active_bw 达峰值 80% 以上是真带宽饱和，走数据量削减；低于 40% 是假 bound，走对齐与合并小搬运。全 pipe 低于 50% 是等待可疑，max 低但求和接近 100% 是串行无重叠指纹。
use_when:
  - PipeUtilization.csv 里 mte2_ratio 均值超过 80%，准备按搬入瓶颈投入优化
  - mte2 占比高但 mte2_active_bw 不到峰值 40%，压搬运次数没有收益
  - 全部 pipe 占比都在 50% 以下，不知道该往哪个方向调
  - 各 pipe 占比都不高但求和接近 100%，怀疑没有流水重叠
platforms: [a2, a3, 950]
exec_model: []
scope: [host]
tags: [domain/profiling, domain/compute-vector, symptom/perf-regression, mechanism/bandwidth-bound, mechanism/scalar-bound, mechanism/double-buffer, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/opstune/rules/l1_single_core_bound_rules.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/opstune/mechanisms/data_copy.md
---

# 单核层瓶颈判定：pipe 占比阈值与 MTE 搬运的真假 bound

## 适用条件

- 已有 msprof 单算子数据（op_summary 与 PipeUtilization.csv 的逐 block 字段），做单核层瓶颈判定与机制选型。阈值主判定来自 msprof 官方文档口径；watch 档与反证折算值来自一线调优实践（a2 与 950 真机案例标定）。
- a2 与 a3 同为 DAV_2201 微架构、阈值共享；950（dav-3510）的 CSV 列名走 aic_/aiv_ 双前缀。910B2 上的 DMA 搬运粒度与对齐实测（CANN 9.1.0）见要点。
- 不覆盖通信类算子的 MTE2 判定（含通信等待空转，单核访存优化无效）；SIMT 并行场景按串行假设解读 pipe 求和前须先确认无重叠。

## 要点

**读数口径。** ratio 类列落在 0 到 1.5 时视为比例、乘 100 归一；判定用各 pipe 的均值（代表整体水位），排名第一的 pipe 记为主导，max 用于长尾观察。派生两个量：各 pipe 均值的最大值、各 pipe 均值之和（串行指纹用）。

**阈值表。**

| 信号 | 判定 | watch 档 |
| --- | --- | --- |
| mte2_ratio | 均值 >80%，或 >70% 且为主导 pipe | >50% 关注 |
| cube_ratio | >80%，或 >70% 且主导 | >40%（MatMul 类正常水位）|
| vec_ratio | >80%，或 >70% 且主导 | 50 到 70% 已有收益空间 |
| mte3_ratio | >80%，或 >70% 且主导 | — |
| fixpipe_ratio | 均值 >80% | >15% 即 512B 对齐预警 |
| scalar_ratio | >80%，或 >70% 且主导 | >30% 查 TilingData 体积与核数 |
| 全部 pipe 均值 <50% | 等待与同步可疑 | <30% 重度等待 |
| max pipe <70% 且 pipe 求和 85 到 115% | 串行无重叠指纹 | 单缓冲改双缓冲方向 |

**MTE2 命中后先分真假 bound。** 理论 MTE2 耗时 = GM 到 UB 数据量除以 GM 峰值带宽。实际耗时接近理论（差小于 20%，或 mte2_active_bw 占峰值 >80%）为真带宽饱和，只走数据量侧：增大单次搬运量（单次小于 16KB 的先加大）、L2 CacheMode（L2 hit 低于 50% 时，只读一次的数据用 CACHE_MODE_DISABLE 防污染）、UB/TBuf 常驻复用、增大 tile 减少搬运次数。mte2_active_bw 低于峰值 40% 为假 bound（占比高但带宽低：小包、非对齐、频繁同步），优先组织侧：512B 地址对齐、把多次小于 20KB 的小块合并成一次大搬运、避免多核同刻访问同一地址（各核 mte2_time 差异大是信号）。fixpipe_ratio 均值 >15% 时叠加查 GM 地址 512B 对齐。机制生效的证据：组织侧修复看 mte2_active_bw 上升，数据量侧修复看 mte2_instructions 下降；噪声带内回退。

**其他 pipe 的反证。** cube 占比 >85% 时用 aic_cube_fops 折算理论利用率，排除空转指令。vec 的 vec_total_cflt_ratio >5% 先解 UB bank 冲突再谈向量化；vec_fp32_ratio >60% 时减 Cast 优先（存在大量 fp16 到 fp32 的转换）。scalar >90% 且 vec/mte 都低时，标量访问与地址计算主导，查指针运算与分支。低占用或串行指纹的方向是流水：Double Buffer、搬运与计算重叠（实践标定的典型收益：单缓冲改双缓冲 1.3 到 2.0 倍、Double Buffer 类 1.2 到 2.5 倍，均待独立复测）。

**910B2 的搬运粒度与对齐实测。** 512B 对齐时，单次搬运从 256B 增到 4KiB，单核带宽从 51.0 到 225.7 GB/s（4.43 倍），48 核从 673.5 到 1524.6 GB/s（2.26 倍）；4KiB 到 64KiB 几乎不再增长（单核 1.01 倍、48 核 1.00 倍）。GM 起点偏移 32B 对比 512B 对齐：256B 与 1KiB 搬运的带宽比约 0.72，4KiB 以上实测点 0.97 到 1.00。估算对齐收益时必须连同每次传输大小一起给结论。

## 验证与边界

- 主判定阈值（>80%、或 >70% 且主导）来自 msprof 官方文档与 CSV 字段说明；watch 档、反证折算（40%/80%）与收益倍数是首期标定值，未独立复测，先作方向参考。
- scalar 判定在来源规则注释里出现过">30% 判定"的文案，与实际执行的 >80%（或 >70% 且主导）不一致，以执行口径为准，>30% 只是关注档。
- 通信类算子被通信污染命中时 MTE2 判定禁用：MTE2 含通信等待空转，单核访存优化无效，改道通信掩盖。
- CSV 缺列时该条判定按跳过处理，不能当成未命中。950 的 AIV 上 SIMT 场景 scalar_ratio 可与 vec/mte 并行超 100%，pipe 求和的串行指纹解释前先确认无并行重叠。
- L2 CacheMode 参数随 SoC 变化，容量与模式按目标芯片核对；搬运机制清单的适用条件逐项见来源机制文档。

## 来源与关联

- 来源：l1_single_core_bound_rules.md（`ops/ascendc/optimizations/opstune/rules/`），支持阈值表、反证条目与跨芯片差异；data_copy.md（`ops/ascendc/optimizations/opstune/mechanisms/`），支持真假 bound 二分、搬运机制清单与 910B2 实测数字。
- 核间层的长尾与切核判定见 [核间层瓶颈判定：长尾、离散度、切核不足、头开销的阈值与反证](multi-core-bound-classification.md)。
- 带宽字段口径与 L2 工作集假象见 [带宽口径：利用率字段差十倍、L2 工作集假象与峰值来源](bandwidth-metrics-caliber.md)。
- 流水占比高但不是瓶颈的判别探针见 [流水占比高不代表瓶颈：发射开销与带宽受限的判别探针](pipe-ratio-not-bottleneck.md)。
