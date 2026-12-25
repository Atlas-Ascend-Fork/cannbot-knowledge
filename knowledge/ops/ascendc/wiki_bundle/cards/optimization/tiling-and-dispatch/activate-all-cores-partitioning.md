---
title: 分核先核对发射核数：删人为行数下限、次轴补切、余数摊匀、核数按工作量收敛
summary: 多核慢先查发射了几个核、每核分到多少活。人为行数地板压低发射数时删地板，numBlocks=min(核数,行数)，实测约 6.2 倍；主切分轴天然不满核时对次轴二次切分或摊平任务网格；余数堆尾核用 min(coreIdx,rem) 两行算术摊匀；nnz 倾斜让按行均分天然不均。反过来，时长与数据量无关而随核数线性涨时按工作量收敛核数，大 case 保留满核。
use_when:
  - profiling 的 Block Num 远小于物理核数，或逐核 cycles 的 (max−min)/max 超过 0.5
  - host tiling 里有 MIN_ROWS_PER_CORE 一类每核最少行数阈值，行数没到阈值倍数时只发射少量 block
  - tokens 不能整除 blockDim，尾核比其他核多一堆行，wall 由尾核决定
  - kernel 时长与数据量几乎无关，却随激活核数线性上涨
platforms: [950]
exec_model: []
scope: [host, cross-core]
tags: [domain/tiling, mechanism/core-imbalance, mechanism/launch-overhead, technique/balance-tail, tool/msprof, api/GetCoreNumAiv, api/SetBlockDim]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/row_reduction_min_rows_floor_underutilizes_aiv.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ol_254_multi_core_outer_blocks_partitioning.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ol_124_aiv_utilization_activation_gate.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/cv_950/mn_multicore_partition.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/2d_tile_grid_round_robin_core_distribution.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/balanced_remainder_row_partition.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/h_row_secondary_core_split.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/launch_core_count_convergence.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/tiling_nnz.md
---

# 分核先核对发射核数：删人为行数下限、次轴补切、余数摊匀、核数按工作量收敛

## 适用条件

- host tiling 决定发射核数与每核工作量的 Ascend C 算子。实测数字全部来自 Ascend 950（56 或 64 个 AIV 核，案例分别用 CANN 9.0.0-beta.2、9.0.1、9.2.0）；min(coreNumAiv, numRow) 一类启核算式与余数摊匀算术是平台无关的整数运算，其他平台按机制推断。
- 不覆盖：需要跨核同步、原子更新或跨核归约的算子（全核路线可能被同步与启动开销反噬，须重新扫核数）；单行可拆多核的形态在本组来源未验证。

## 要点

**第一判别：发射了几个核、每核分到多少活。** msprof sample-based 采集后查逐核 cycles：

```bash
msprof --output=<out_dir> --ai-core=on --aic-metrics=PipeUtilization --task-time=on \
  --sample-based=on <perf_app> ...
sqlite3 <out_dir>/device_0/sqlite/ai_vector_core.db \
  "SELECT coreid, SUM(pmucount) FROM task_cyc GROUP BY coreid ORDER BY coreid;"
```

AIV-only kernel 的逐核数据在 ai_vector_core.db，aicore.db 的 task_cyc 表为空，别当采集失败。(max−min)/max 超过 0.5 即显著负载不均；一例按行均分的稀疏算子实测 28 忙核对 28 空闲核、max/min 约 26.2 倍、(max−min)/max 为 96.32%。op_summary 按 op 聚合看不到每核偏斜，逐核表必须单独查。

**发射不足的三种根因与处理。**

- 人为地板：自设的每核最少行数（如 MIN_ROWS_PER_CORE=1024）把 numBlocks 压在行数阈值上。删地板，改 `numBlocks = min(coreNumAiv, numRow)`，coreNumAiv 取自 `platform_ascendc::PlatformAscendCManager::GetInstance()->GetCoreNumAiv()`：前者覆盖可用 AIV，后者避免空 block。实测行归约算子删地板后平均约 6.2 倍（独立复现约 5 倍），而 batched DMA 只有约 1.18 倍，主因是核数不是搬运。
- 主切分轴天然不足：分组数、outer 行数或 plane 数（N×C）小于核数。两条出路：对可独立的次轴二次切分，`S = min(coreNum/P, hOut)`、`blockDim = P*S`，kernel 里 blockIdx 二维分解（planeGroupIdx = blockIdx/S，rowChunkIdx = blockIdx%S），S=1 时与原切分逐位一致；或把形状摊平成二维 tile 网格，`SetBlockDim(min(totalTileNum, coreNum))` 后 round-robin 分发，实测一例 Block Num 从 1/4 升到 64/50、目标 case 合计 27.88 倍零回归。分组类算子用（分组，行块，列块）全局取模认领，边界表在设备侧流式解码避免主机回读，行向任务不足时把列维纳入分区、充足时退粗粒度免得跨核同步翻倍。
- 数据倾斜：每核工作量由 nnz 决定且逐行不规则时，按行数均分天然不均，前重后轻让约半数核空转。Device 侧 prefix-sum 切分或 SIMT 多线程路径是候选方向，来源中未实测。

**改核数前先过激活门。** 在 AIV 池内重分工作的改造（多 AIV 协作一行、单 AIV 吞多行）只有基线核未吃饱时才有收益：先按 case 算 ceil(行数/总 AIV)，全部 case 大于等于 1 时机制失活，别投入，转去查每行标量开销、MTE2 与向量重叠、算子融合。host 侧判定式：B 小于 TOTAL_AIV/P_target 走满配，B 大于等于 TOTAL_AIV 时分区退化为单 AIV 路径。

**余数摊匀。** tokens 不能整除 blockDim 而余数全堆尾核时，wall 等于尾核串行行数。kernel 内两行整数算术摊匀：

```cpp
rem      = tokensNum - perCoreTokens * blockDim;        // ∈ [0, blockDim)
myStart  = coreIdx * base + min(coreIdx, rem);
myTokens = perCoreTokens + (coreIdx < rem ? 1 : 0);
```

每核行数差至多 1，区间保持连续；rem=0 时划分与旧代码逐字节一致，可当对照。实测 fused 算子目标 8 case 合计 2.95 倍。全核并发后 MTE2 聚合带宽争用会封顶收益。

**反向：核数太多也是病。** 时长近似「截距 + 斜率×激活核数」且对数据量弱敏感时（3KB 与 1.5MB 的 case 贴同一 6.2us 地板；21 个元素与 26 万个元素同为约 9.4us），闲置核白付每核固定 prologue（InitBuffer、事件对、计划预取）。按工作量反解 blockDim 再 clamp 上界，如 `clamp(ceil(totalBytes/16KB), 1, min(coreNum, totalLength))`；实测三例 3.10、1.44、1.17 倍。约束：大而带宽受限的 case 保留满核；缩核后 host 侧展开量随之下降；每核预算按算子实测，dtype 访存宽度不同预算不同。

## 验证与边界

- 实测平台均为 950：删地板约 6.2 倍（CANN 9.0.1）、二维 tile 网格 27.88 倍、余数摊匀 2.95 倍、H 行二次切分 2.12 倍（一 case 3 到 48 核 17.76 倍）、核数收敛 3.10/1.44/1.17 倍、逐核不均判别（CANN 9.0.0-beta.2）。倍数都是单算子成对对照，不外推。
- 二维 tile 网格的副作用：部分健康小 shape 的活动核数可能从 64 降到 totalTileNum，须全量 case 确认无回归；DataCopyPad byte 模式 blockLen 与 stride 上限 65535，非 32B 对齐列长的缓冲按对齐长度分配。
- 分区与认领的红线：空分组不产块也不推进块序号，但行边界累计必须先推进；取模相位跨分组延续，算错即漏块或重复块；混排形态下向量核编号要除以每核子块线程数还原口径，矩阵与向量两路认领必须同源，否则死锁或数值错。
- 每核工作量极小或行间高度不均的算子，全核路线可能被启动开销反噬；次轴切分的前提是行间无写依赖；outer_blocks 只有 1 到 2 个时单核更省。
- 「host 读不到 device 内存做按 nnz 切分」是推理出的架构约束，未实测；若平台提供直读能力则该限制不成立。

## 来源与关联

- 来源：row_reduction_min_rows_floor_underutilizes_aiv.md、tiling_nnz.md（`ops/ascendc/runbooks/performance/`），支持删地板配方、逐核判别命令与 nnz 倾斜形态；ol_254_multi_core_outer_blocks_partitioning.md、ol_124_aiv_utilization_activation_gate.md（`ops/ascendc/optimizations/`），支持可切分判定、nblk 上限与激活门；mn_multicore_partition.md 与 vec_950 下的 2d_tile_grid_round_robin_core_distribution.md、balanced_remainder_row_partition.md、h_row_secondary_core_split.md、launch_core_count_convergence.md（`ops/ascendc/optimizations/ascendc_performance_strategy/`），支持取模认领、二维网格、余数摊匀、次轴切分与核数收敛。
- 切核不足在机制表中的位置与三层建模见 [多核 tiling 调优机制表](ascendc-tiling-mechanisms.md)。
- AIV 占用与 MIX 核型声明见 [纯向量 kernel 声明 AIV_ONLY](kernel-ratio-aiv-utilization.md)。
- 核间层瓶颈的判定规则见 [核间层瓶颈判定](../profiling/multi-core-bound-classification.md)。
