---
title: 跨步取数别逐元素读 GM：先读超集窗口，再在 UB 内用向量 Gather 压实
summary: 末轴跨步大于 1 的元素选择，逐元素 MTE2 小块或逐 lane 读会把有效带宽压到远低于 HBM。先判 P×元素宽是否不超过 32B 或为 32B 倍数，再用一条 2D 描述符读覆盖目标的连续超集或每元素一个 32B 窗口，并在 UB 内用向量 Gather 一次压实；只换读不换压实通常没有收益。
use_when:
  - profile 里 mte2 接近饱和但有效带宽远低于 HBM，代码是逐元素 DataCopyPad 小块
  - SIMT 路径 VEC 饱和、LSU 加载发射率封顶而 DRAM 远未吃满
  - 标量索引数组逐元素 GetValue，profiler 口径 aiv_scalar_ratio 在 0.8 以上
  - 索引批量预取后仍没变快，每个 payload 仍是独立的 GM 到 UB 再到 GM
platforms: [950]
exec_model: [simd, regbase, simt]
scope: [kernel, host]
tags: [domain/data-movement, symptom/perf-regression, mechanism/bandwidth-bound, mechanism/dma-stride, technique/batch-copy, technique/vectorize-scalar, api/DataCopyPad, api/DataCopyExtParams, api/Gather, api/GetValue, tool/msprof, error/341]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/superset_window_read_vector_gather_compaction.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/index_scalar_bulk_mte2_ub_resident_lesson.md
---

# 跨步取数别逐元素读 GM：先读超集窗口，再在 UB 内用向量 Gather 压实

## 适用条件

- 末轴（或最内层 run）跨步 P 大于 1 的 strided 拷贝与元素选择，元素宽 es 为 2、4、8 字节；选路判据与红线出自 950 策略集，标量索引数组的结论在 Ascend 950DT（64 AIV 核）单设备实测。
- 不覆盖：外层 stride 含负值（需要降序 gather 变体）；P·es 既大于 32 又不是 32 的倍数；dtype 不是 2、4、8 字节；P 等于 1 的连续搬运直接用连续拷贝。

## 要点

**三类逐元素形态，画像各不相同。**

| 形态 | 代码特征 | profile 特征 |
| --- | --- | --- |
| MTE2 逐元素小块 | `blockLen=sizeof(T)`、`srcStride=(P-1)*es` | mte2 接近饱和，有效带宽远低于 HBM |
| SIMT 逐 lane 读 | 每 lane 一次 LDG 加一次存 UB | VEC 饱和、LSU 发射率封顶，DRAM 远未吃满 |
| 标量 GetValue | 每行多次离散 GM 标量读 | `aiv_scalar_ratio` 达 0.8 以上，Scalar 引擎串行主导 |

**选路判据。** P·es 不超过 32 时选超集读：目标集合 `{base+i*P}`，一条 2D `DataCopyExtParams` 描述符读 `[base, base+(cols-1)*P]`，`blockCount=rows`、`blockLen=((cols-1)*P+1)*es`、`srcStride=rowStep-inSeg`，读放大恰为 P。P·es 超过 32 且 es 为 4 或 8、`(P*es)%32==0`、窗口落点 `(baseOff*es)%32 + es <= 32`、所有行距是 32 的倍数时，选 32B 窗口读：每元素一个 32B 扇区，放大 32/es。其余回退逐元素。

**DMA 读与向量压实必须同时上。** 对照实验证实：只把读换成 DMA 超集、压实仍在 UB 内逐元素拷贝，通常没有收益甚至更差，瓶颈是每元素指令而非读的引擎。压实在 `__simd_vf__` 内做：索引向量用 Arange、Muls 构造一次，行循环内复用；每 256B slice 一条 Gather（b16 用 128 lane、b32 用 64 lane），Gather 后 StoreAlign 到 outPitch 行距。例外是大 P 的窗口读：它把每元素物理字节从 128B 线降到 32B 扇区，即使压实仍逐元素也能获益，收益归因是降物理读放大。

**窗口读的块形态不同。** 窗口读必须 `blockCount=rows*cols`、`blockLen=32`、`srcStride=P*es-32`，基址回退到窗口起点 `srcElem -= winOff/es`；沿用超集读的 `blockCount=rows`、`blockLen=cols*32` 会读到连续内存。

**两条字节级红线。** `GlobalTensor<uint8_t>` 的下标是字节，DMA 基址按元素算必须乘 `sizeof(T)`，漏乘的典型症状是 core0 全对、其余 core 全错。PaddingMode::Normal 下 UB 块按 `ceil32(blockLen)` 推进，搬入落位的行距与计算链取行的行距必须是同一个值；写出时 `srcStride=(outPitch-outSeg)/32` 用 32B 单位、GM 侧 `dstStride=rowLen*es-outSeg` 用字节单位。任一侧不一致的症状是只有首个 block 正确。

**标量索引数组的同族做法与边界。** 每行多次标量 GM `GetValue` 在 Scalar 引擎上完全串行。把本核行块对应的索引片段按行块整块 MTE2 搬入 UB 常驻 TBuf，行内改读 `LocalTensor.GetValue`：热 case 实测总加速 1.125x（2628.9 到 2336.6us），最热单例 1.335x，精度 20/20。host 侧 chunk 行数向下对齐到 8 保证 blockLen 32B 对齐；列优先 2D 拷贝 `dstStride=0` 是正确值，误设 `blockLen/32` 会让 UB 空间加倍并出现 `[1,0,1,0,...]` 交替零值。固定开销有两项：UB chunk 分配与每数组每 chunk 一条描述符，在 median 小于 15us 的小 workload 上占比放大，实测 5% 到 6% 单点回归（0.944、0.944、0.947）；K 不小于 4 且 median 大于 50us 时收益才覆盖开销，低流量 case 保留 GM 逐元素路径。

**UB 预算与切分。** 双缓冲下 UB 须容得下 `2*rows*(inPitch+outPitch)` 加尾对齐余量，超了减行数；优先按整行切核消除头尾碎片；行块高度按 es 分档选取，避免行摊销消失加单块过大。压实用 SIMT 保留时，launch 必须声明 `dyn_ub_size` 覆盖 SIMT 的 TPipe 占用，否则 UB 访问窗口塌缩报 errcode 341。

## 验证与边界

- 选路判据、窗口块形态与归因结论出自 950 策略集；标量索引数组的提升与三个小 workload 回归都是稳定观测（波动在阈值内，重采无法翻案），采集自 Ascend 950DT 单设备。
- rows 为 1 且 P·es 不超过 32 时逐元素路径已足够快，超集读按 rows 大于 1 门控；极小输出上新通路的固定开销需实测。
- 从热 case 收益外推全部 case 已被证伪一次：K=8 热 case 的 1.335x 不能证明 K=1 的小 case 同样有效。
- UB 预算装不下时表现为 InitBuffer 断言失败或设备错误 507015。
- 负外层 stride 的降序变体、超集宽度超出 UB 一次容纳量时的分块策略，来源未给出。

## 来源与关联

- 来源：superset_window_read_vector_gather_compaction.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持选路判据、DMA 加压实的归因与字节级红线；index_scalar_bulk_mte2_ub_resident_lesson.md（同目录），支持标量索引数组整块搬入的收益数字、dstStride 口径与小 workload 回归边界。
- 随机不可合并索引是另一个极端，见 [随机 gather 的逐元素 DMA 开销主导，改 SIMT 直访 GM](random-gather-simt-gm.md)。
- Gather 按整条 256B 读 offset 张量的越界见 [Gather 读 offset 张量越界](../../debugging/runtime-faults/err-507035-gather-256b-overread.md)。
- 逐元素 DataCopyPad 的搬运放大倍数判别见 [逐元素 DataCopyPad 搬运放大数十倍](../../implementation/data-movement/per-element-datacopypad-amplification.md)。
