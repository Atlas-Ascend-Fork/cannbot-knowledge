---
title: 规则切片搬运从 NDDMA 换成 burst：块长小且 MTE2 未饱和时才换
summary: NDDMA MultiCopy 每条描述符带与字节数无关的固定开销，块长只有 64B 到 128B 时压过有效带宽。规则切片（块长一致、行距固定）改用 burst DataCopyPad 后同字节吞吐更高，两侧连续时塌缩成一条 1D burst，并删掉 NDDMA 路径的描述符缓存刷新。广播语义、不规则切片和已饱和的带宽不适用。
use_when:
  - msprof 里 aiv_mte2 占比最高，字节除以 MTE2 时间却远低于峰值
  - 内层循环每次发几十条 NDDMA 描述符，单条块长只有 64B 或 128B
  - 范式文档把 TBuf 加 NDDMA 写成规范路径，想确认默认引擎能不能换
platforms: [950]
exec_model: [simd]
scope: [kernel]
tags: [domain/data-movement, symptom/perf-regression, mechanism/dma-stride, mechanism/bandwidth-bound, technique/batch-copy, technique/ab-compare, api/DataCopy, api/DataCopyPad, api/DataCopyExtParams, api/DataCopyPadExtParams, api/MultiCopyParams, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/nddma_to_burst_engine_substitution.md
---

# 规则切片搬运从 NDDMA 换成 burst：块长小且 MTE2 未饱和时才换

## 适用条件

- 950 上 GM 与 UB 之间的规则切片搬运（elementwise 行式流、位置编码类算子的两半、reduce 的 strided 输入、layout 变换的规则切片），切片形态规则、块长一致、行距能用固定 stride 表达时适用。
- 收益条件：aiv_mte2 是主导流水，或块长小于 128B（描述符固定开销占比高）；块数不超过 4095、块长不超过 65535。
- 来源是性能策略文档，给出的是机制与边界，没有逐算子的实测数字；收益要用 profiler 核对，见验证与边界。310P 没有 DataCopyPad，这套替换不适用。

## 要点

**先判断值不值得换。** NDDMA（`DataCopy<T,N>` 配 MultiCopyParams）是为多维坐标和描述符缓存设计的通用搬运器，成本里有一项与字节数无关的每描述符固定开销（解码、跨步跳转、DCI 缓存维护）。块长只有 64B 或 128B 时，这份开销压过有效字节。burst `DataCopyPad` 是更薄的引擎，一条 `DataCopyExtParams` 直接描述 blockCount、blockLen、srcStride、dstStride，没有多维坐标和描述符缓存。两种引擎搬同一份字节时，burst 的固定开销显著更低。范式文档常把 NDDMA 写成规范路径，默认引擎本身值得质疑。

用 msprof 看 MTE2 时间占比：占比高、且字节数除以 MTE2 时间远低于带宽峰值，是典型的描述符开销主导；若已接近峰值，换引擎没有收益。

**改写方法。** 把每条 `DataCopy<T,N>(dst, src, MultiCopyParams)` 改成 `DataCopyPad(dst, src, DataCopyExtParams, DataCopyPadExtParams)`：

| 参数 | 填什么 |
| --- | --- |
| blockCount | 行数 |
| blockLen | 行字节数 |
| srcStride | GM 行间字节间隔 |
| dstStride | UB 行距（32B 块数） |

行内两侧连续时（一行 D 个元素在 GM 连续），整个 `[tr][D]` tile 塌缩成 blockCount=1 的一条 1D burst，读占空从 50% 升到 100%。改完删掉 NDDMA 路径专用的描述符缓存刷新（DCI flush）代码，否则留下无效开销。

**正确性红线。**

- 单位不可混算：`DataCopyExtParams` 的 blockLen、srcStride 以字节计，dstStride 以 32B 块计；NDDMA 的 loopDstStride 以元素计。
- 上限：blockCount 不超过 4095，blockLen 不超过 65535；超限拆多条描述符或降行数。
- DataCopyPad 会把每个 block 垫到 32B；UB 行距恰为 ceil32(行长) 时 dstStride 填 0。
- NDDMA 支持外层维的 stride-0 广播（cos、sin 一类的 b 广播），burst 完全没有广播语义：需要广播时保留 NDDMA 或改显式循环。最内层维的 stride-0 在 NDDMA 上也不广播而是连读，见[另一张卡](nddma-config-padding-broadcast.md)。
- 切换后 UB 行距按 32B 垫齐，VF 侧的行距要同步改，否则读到错位数据。

**不换的情形。** 需要多维广播；切片高度不规则（列下标不连续）该走 gather；块长已大且连续（512B 以上）时差异被带宽稀释；后端不提供 DataCopyPad。

**与描述符合并的关系。** 把逐行多条描述符合并成一条多块描述符解决的是描述符条数；本卡解决的是引擎选择。两者可叠加：先换引擎，两侧连续时再把块数塌缩成 1。

## 验证与边界

- 来源是性能策略文档，标注为通用策略，未附逐算子实测数据；固定开销更低是机制论证，同字节吞吐的提升要自己用 profiler 的 MTE2 时间与字节数核对，再看墙钟。
- 块长 64B 或 128B、全程 NDDMA 的现状描述来自该文档归纳的常见实现；具体算子要先确认自己的块长。
- 收益只在 MTE2 尚未带宽饱和时兑现；满核 MTE2-bound 时换引擎无收益。
- blockCount、blockLen 的上限与单位换算按文档口径书写，属 API 契约，跨架构或换版本先核对接口头。
- 读占空 50% 到 100% 的数字出自该文档的位置编码类算子场景，换 shape 后要重测。

## 来源与关联

- 来源：nddma_to_burst_engine_substitution.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持引擎对比、改写方法、单位红线与不适用清单。
- NDDMA 的尾轴填充与广播约束见 [NDDMA 尾轴要显式右填充，最内层 srcStride=0 不广播而是连读](nddma-config-padding-broadcast.md)。
- DataCopyExtParams 的单位与尾块语义见 [DataCopyExtParams 的 stride 单位与尾块取整](datacopyextparams-stride-tail-round.md)。
- 描述符条数的合并手法见 [合并小搬运以减少发射次数](../../optimization/memory-and-cache/merge-small-transfers.md)。
