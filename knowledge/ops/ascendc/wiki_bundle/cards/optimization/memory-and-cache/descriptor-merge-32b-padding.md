---
title: 逐行小描述符主导 MTE 开销：借 32B 补齐行距合并成整 tile 一条
summary: DataCopyPad 的 Normal 模式把 UB 侧每块自动补齐到 32B，块推进步长恰为 AlignUp(块长,32)。当 UB 行距等于该补齐值、GM 侧行距可由 dstStride 表达时，逐列或逐行的多条小 DMA 合并为 blockCount=N 的一条描述符；读侧同一契约让 UB 行基恒 32B 对齐，Gather/Scatter 前端可整体换成对齐计算链。
use_when:
  - 奇数 C 或行宽非 32B 倍数时每个输出列各发一条 DataCopyPad，MTE 指令条数远多于 tile 数
  - profiler 画像里 aiv_mte3_time / Duration 明显偏高，且行宽补齐值 Cp 不等于 C
  - 非对齐行宽的算子整域用 Arange、Adds、Gather、Scatter 拼索引，每元素 vec 开销是对齐同 dtype 的两三倍
  - 整行一次搬入后向量计算错位或越界，怀疑 UB 行距与搬运推进步长不一致
platforms: [950]
exec_model: [simd]
scope: [kernel, host]
tags: [domain/data-movement, symptom/perf-regression, mechanism/dma-alignment, mechanism/dma-stride, technique/batch-copy, technique/align-tile, api/DataCopyPad, api/DataCopyExtParams, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/wide_descriptor_store_collapse.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/mte_row_pad_strided_staging.md
---

# 逐行小描述符主导 MTE 开销：借 32B 补齐行距合并成整 tile 一条

## 适用条件

- Ascend 950 上用 DataCopyPad 搬入或写出的向量 kernel，行宽（行内块长）不是 32B 整数倍，当前按每列或每行提交描述符，搬运条数成为 MTE 开销主项。
- 写侧合并与读侧行槽垫整是同一对齐契约的两个方向，来源均出自 950 策略集；收益数字来自 softmax 非对齐主路径的 A/B 实测（950）。
- 不覆盖：GM 侧非紧凑（带 stride 的 view）；UB 行距不等于 AlignUp(行字节, 32) 的布局（例如人为补到 C+8 这类非 16 元素倍数）；fp32/bf16 需按 32B = 8 元素重算对齐粒度后另行判断。

## 要点

**先判发射条数是否主导。** profiler 画像里 `aiv_mte3_time / Duration` 明显偏高（来源给的显著门槛为 0.3 以上），同时 `Cp != C`（fp16 行宽补齐后行距变化）或 `dimC × elemBytes % 32 != 0`。代码形态有两种：写侧每个输出列一条 `blockCount=1` 的描述符，一个 tile 最多几十条小 DMA；读侧整域用 Arange、Adds、Gather、Scatter 向量前端逐 lane 寻址，非对齐每元素 vec 开销达对齐同 dtype 的 2 到 3 倍。

**机制。** 带 `PaddingMode` 的 Normal 模式把每个 block 在 UB 侧补齐到 32B，源地址按 `AlignUp(blockLen, 32)` 步进。fp16 奇数 C 时 `Cp = CeilAlign(C, 16)`，`AlignUp(C*2, 32)` 恰好等于 padded 行距 `Cp*2`；GM 侧紧凑布局行距为 `C*2`，用 `dstStride=0` 表达。两侧同时成立，一条描述符就能跨过行隙，成本从"每条搬多少字节"变成"描述符条数"。

**写侧合并。** 用带 `PaddingMode::Normal` 的原型，把逐列描述符换成整 tile 一条：

```cpp
// 逐列：tx 条描述符，每列一条
DataCopyPad(yGm[(yBase + i) * C], colLocal[i], oneCol, pad);
// 合并：blockCount=tx、blockLen=C*2、srcStride=0、dstStride=0
DataCopyExtParams tile{tx, C * 2, 0, 0};
DataCopyPad(yGm[yBase * C], tileLocal, tile, pad);
```

GM 目的地址从逐列 `(yBase + i) * C` 改为整 tile 的 `yBase * C`。改完先在小 shape 上做逐元素比对，再跑全量。

**读侧行槽垫整。** 搬入用行粒度 strided 描述符 `DataCopyExtParams{blockCount=tileRows, blockLen=dimC*e, srcStride=0, dstStride=0}`，UB 侧行槽由 MTE 自动垫到 32B 行距，UB 内行基恒 32B 对齐。计算链换成行距参数化的对齐前端，行距取 padded 值；尾 chunk 掩码宽度保持实际 dimC，pad 道全程被掩码隔离，不进任何归约和写出；GM 布局不变，每行只搬实际字节。数值是位级等价的结构转换。

**红线。**

- `srcStride=0` 只在 UB 行距等于 `AlignUp(块长, 32)` 时正确；前提不成立的后果是整行错位，不是局部误差，出现错位立即回退逐列或逐行。
- `blockCount` 是 uint16_t，上限 65535；一次搬整行的大 outW 需要分段。
- host 侧 UB 预算按 padded 行距重算，例如 `4×AlignUp(dimC*e,32)+AlignUp(dimC*4,32)+32` 的口径；极端紧的 shape 批行数可能塌到 1 行，收益被批数上升抵消，改完核对批行数实际值。
- 行距参数化改动面覆盖计算链、kernel 搬入搬出与 host tiling 三处，任一处漏改表现为数值错误或越界。

## 验证与边界

- 读侧整体改写（行粒度 strided 搬入 + 行距参数化计算链）在 950 softmax 上 A/B：26.259→21.110us（1.2439x），10 对 ABBA 全部加速（最小 1.2350），非对齐命中 case 单例下降 36% 到 57%，对齐域与降级域保持在噪声带内，精度 20/20 通过。
- 每元素 vec 开销实测（950）：非对齐 fp32 为 10.6 与 6.8 ns·K，对齐 fp32 为 3.5 与 1.9；bf16 非对齐 5.7、对齐 2.8。
- 写侧合并的来源是同目录的稳定策略卡，给出条件与红线；这里引用的具体收益倍数来自读侧 softmax 实测，写侧单例倍数来源未单独给出。
- pad 道未被掩码完整隔离会污染归约（Max、Add）或出口写出，位级等价的论证依赖掩码宽度等于 dimC。
- stride 的单位口径（GM 侧字节、UB 侧 32B 块）与尾块取整规则见 [DataCopyExtParams 的 stride 单位与尾块取整](../../implementation/data-movement/datacopyextparams-stride-tail-round.md)。

## 来源与关联

- 来源：wide_descriptor_store_collapse.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持写侧合并的机制、条件与正确性红线；mte_row_pad_strided_staging.md（同目录），支持读侧行槽垫整契约、实测收益与 UB 预算约束。
- 固定步长选元素的读侧压实见 [跨步取数先读超集窗口再用向量 Gather 压实](strided-gather-read-superset-window.md)。
- 逐元素小搬运的放大判别见 [逐元素 DataCopyPad 搬运放大数十倍](../../implementation/data-movement/per-element-datacopypad-amplification.md)。
