---
title: 合并小搬运降发射次数：读侧批预取、写侧整批写，UB 行带额外间隙的批量搬出在 950 实测回归
summary: 每行或每元素一条小搬运时，描述符发射、跨管线同步与队列往返随行数线性增长。先确认是发射 bound 而非带宽 bound，再把连续范围折叠成单条批量搬运：读侧整段预取配一次同步，写侧行连续时一次写回，tiny-row 用 blockCount 行批量，950 上实测 6.18 倍与 7.21 倍。UB 行带额外 padding 间隙的批量搬出实测精度回归，该形态定位清楚前不要用。
use_when:
  - msprof 里 mte2 或 mte3 管线利用率高，单条搬运只有几百字节
  - 循环里每行一条 DataCopyPad，行字节在 256B 上下，行数上千
  - 打算把 UB 到 GM 的逐行写回改成 blockCount 批量，UB 行之间还有 padding 间隙
  - 合并写回后 mte3 时间没降，不知道收益去哪了
platforms: [950, a3, a2]
exec_model: [simd]
scope: [kernel]
tags: [domain/data-movement, symptom/perf-regression, mechanism/sync-overhead, mechanism/bandwidth-bound, technique/batch-copy, technique/ab-compare, api/DataCopyPad, api/DataCopyExtParams, api/GetValue, api/WaitFlag, api/PipeBarrier, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/tile_merged_dma_eliminate_mte2_issue_bound.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/multirow_strided_datacopy_tiny_row.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/consecutive_row_batch_pipelined_staging.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/fa_a3/contiguous_datacopy_coalescing.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p56_datacopy_batch_output.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/ol_46_a_single_datacopy_transfer_must_be_16kb_for_best_b.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/copyout_blockcount_batch_regression.md
---

# 合并小搬运降发射次数：读侧批预取、写侧整批写，UB 行带额外间隙的批量搬出在 950 实测回归

## 适用条件

- kernel 以"行"或"元素"为最小搬运单位，行字节只有几百 B、循环次数大；每个工作项都要付一条描述符、一次向量调用、一次跨管线同步、一轮队列往返的固定成本。
- 实测平台：tile 级合并与 tiny-row 行批量在 Ascend 950PR（CANN 9.2.0）完整实测；读侧预取与写侧整批的策略沉淀在 a3，循环外统一写回形态在 a2，两处收益未附量化数字。
- 不覆盖按运行时索引取数的随机 gather，它不构成可合并的连续范围；只合并源与目的都连续（或可由规则 stride 表达）的范围。

## 要点

**先判发射 bound 还是带宽 bound。** 发射 bound 的三个信号：单条搬运字节数远小于 2KiB（单条 DMA 的带宽拐点量级在 2KiB 附近；单次搬运低于 16KB 时带宽利用率明显下降，fp32 tile 取 4096 元素、fp16/bf16 取 8192 元素是合理下限）；搬运条数随行数线性增长（每行一条描述符）；msprof 显示对应管线利用率高而折算有效带宽低。实测实例：逐行 256B 小片段搬运使 MTE2 发射与描述符利用率到 0.78，融合算子比等价非融合算子链慢约 2.4 倍。是发射 bound 才合并；字节数对得上带宽上限的，去调 tile 尺寸或布局，合并没有收益。

**三种合并形态按布局选。**

| 形态 | 适用布局 | 做法 |
| --- | --- | --- |
| 读侧连续预取 | 索引、元数据数组在 GM 连续 | 完整块 DataCopy 加尾块 DataCopyPad 对齐到 32B，一次 MTE2 到 S 的 `WaitFlag` 守卫全部下游 `GetValue`；按 realIdx 取的数据行保持逐元素 gather |
| 写侧整批写回 | GM 侧行连续（行距等于行长，无 gap），UB 内结果连续 | 循环内只算不搬，循环外一条 DataCopy 写回 dealRows 乘 rowLen；收益看 scalar 时间下降，mte3 时间可能只微变 |
| tiny-row 行批量 | rowLen 不超过 segLen、每行独立迭代、行距可用固定 stride 表达 | blockCount=batchRows 的 strided DataCopyPad 搬入搬出，每核迭代数按 batchRows 缩减 |

实测数字：950 上融合算子把逐行 256B 搬运折叠成 tile 级合并（行字节 32B 对齐时单条连续直拷，非对齐时 blockCount 行批量），同协议 6.18 倍，精度 18/18；tiny-row 算子按 batchRows 合并后有效 case 合计 7.21 倍（单 case 12.28 到 19.85 倍），每核迭代数量级下降（一例约 15625 到约 12）。

**行批量搬入的 32B 行距语义。** GM 到 UB 用 DataCopyPad 的 Normal 模式行批量时，UB 侧行距自动补齐到 AlignUp(行长, 32)，向量函数按这个行距取行；行字节本身 32B 对齐时可直接单条连续直拷（blockCount=1、rows 乘 rowBytes）。字段上限：blockLen 与 stride 按字节计且不超过 65535，blockCount 不超过 4095；UB 预算按 batchRows 乘对齐行字推导，host 与 kernel 的对齐单位必须一致。

**K 行合成一块时的对齐与流水红线。** 每行一个块（blockCount=K、块内 srcStride=0）时 UB 行基址按 ceil32(块长) 推进，天然 32B 对齐，向量 LoadAlign 可直接用；图省事用整段连续拷贝（blockCount=1）时行基址等于行字节乘行号，非 32B 对齐会触发向量核异常且代码层不报错，极难定位。缓冲尾部留一个向量长度的余量：按 256B 载入的最后一段会读到行尾之后最多 255B。队列深度为 2 时先 DeQue 当前块再 Alloc 发下一块，顺序颠倒会卡死；空闲核必须跳过前导发射，否则构造出非法长度描述符。整批做一次 V 到 S 同步，批内多条向量调用之间不再插同步。

**UB 到 GM 批量搬出的布局边界（正反成对实测）。**

- 可用形态：UB 行距恰好等于 AlignUp(行长, 32)（由 dstStride=0 的自动推进表达）、GM 侧行连续，blockCount=rows 批量搬出。950PR 与 CANN 9.2.0、bf16 实测 18/18 通过。
- 回归形态：UB 行带额外 padding 间隙（行距大于 AlignUp(行长, 32)），用 srcStride（32B 块单位）表达间隙做批量搬出。depthwise conv 的 fp32/fp16/bf16 三个路径实测通过率从 71.4% 回落到 64.3%，fp32 5x5 用例报 `[FAIL] MERE=8.06e-01 (thr 1.22e-04), MARE=2.02e+03`；参数表面合规（blockLen 224B 已对齐、srcStride=1 块），机制未定位，回退逐行加 `PipeBarrier<PIPE_ALL>()` 后恢复 71.4%。机制定位清楚之前，行带额外间隙的 UB 到 GM 批量搬出不要用。

**重构纪律。** 搬运模式的"等价替换"必须全量回归；一次只改一个 dtype 路径，失败时才能隔离参数组合。写侧合并后用 scalar 时间与对应管线时间共同归因，只看 mte3 时间会把有效改动误回退。

## 验证与边界

- 实测：6.18 倍与 18/18 来自 950PR CANN 9.2.0 的融合算子（同协议成对，且与 host-only tiling 重平衡候选成对对比约 3.45 倍）；7.21 倍来自 950 的 tiny-row elementwise；71.4% 到 64.3% 的回归与回退恢复来自 950PR CANN 9.2.0 上板 ST。
- 读侧预取与写侧整批的通用策略（a3）与循环外统一写回（a2）未附量化收益，采纳前自行 A/B。
- 16KB 单条搬运下限是单次观测沉淀（来源状态 draft），2KiB 拐点为量级判断，换平台先重新对表。
- 失效条件：行字节非 32B 对齐且行数极大时，行批量分支的描述符数仍随行数线性增长，合并收益退化；带广播维或超长 R 的场景不在已验证覆盖内；行带额外间隙的 UB 到 GM 批量搬出见上，判不可用。

## 来源与关联

- 来源：tile_merged_dma_eliminate_mte2_issue_bound.md（`ops/ascendc/runbooks/performance/`），支持发射 bound 判别、tile 级合并写法与 6.18 倍实测；multirow_strided_datacopy_tiny_row.md 与 consecutive_row_batch_pipelined_staging.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持 tiny-row 行批量、K 行 staging 的对齐与流水红线；contiguous_datacopy_coalescing.md（`ops/ascendc/optimizations/ascendc_performance_strategy/fa_a3/`），支持读侧预取、写侧整批与同步塌缩规则；p56_datacopy_batch_output.md（`contrib/ascendc/runbooks/performance/`），支持循环外统一写回形态；ol_46_a_single_datacopy_transfer_must_be_16kb_for_best_b.md（`ops/ascendc/runbooks/performance/`），支持 16KB 单条搬运下限；copyout_blockcount_batch_regression.md（`ops/ascendc/runbooks/precision/`），支持 UB 行带间隙批量搬出的回归边界。
- DataCopyExtParams 的 stride 单位与尾块取整见 [DataCopyExtParams 的 stride 单位与尾块取整](../../implementation/data-movement/datacopyextparams-stride-tail-round.md)。
- 逐元素 DataCopyPad 的搬运放大见 [逐元素 DataCopyPad 搬运放大](../../implementation/data-movement/per-element-datacopypad-amplification.md)。
- 单核层 bound 判定规则见 [单核层瓶颈判定](../profiling/single-core-bound-classification.md)。
- 轻计算 tile 下 TQue 自动预取不重叠的补法见 [轻计算 tile 的显式预取](../pipeline/explicit-prefetch-thin-tiles.md)。
