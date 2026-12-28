---
type: Runbook
title: MlaEpilogue 尾部融合的 A3 调优：分档、门界与测量口径
description: MlaEpilogue（partial RoPE + 8 批 GEMM + B 转置 GEMM，arch22 单次 MIX launch）在 Atlas A3 上的调优案例。按收益排序列出中间结果 NZ 直连、权重转换门控、行主 RoPE、N 分核对齐与分档，给出 cold-L2 测量口径、35 形状的链/融合对照和同一协议下被否决的 13 个方向。
tags:
- task.optimization
- topic.performance.analysis
- topic.tiling
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/Ascend/flashinfer-ascend/merge_requests/174
  role: evidence
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/csrc/kernels/models/deepseek_v4_1/mla_epilogue_a3/op_host/arch22/mla_epilogue_tiling.cpp
  role: implementation
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/csrc/kernels/models/deepseek_v4_1/mla_epilogue_a3/op_kernel/mla_epilogue.cpp
  role: implementation
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/csrc/kernels/models/deepseek_v4_1/mla_epilogue_a3/op_kernel/arch22/mla_epilogue_tiling_key.h
  role: implementation
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/docs/operators/models/deepseek_v4_1/mla_epilogue_a3.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-knowledge/issues/209
  role: evidence
created_at: '2026-12-24T06:36:00Z'
updated_at: '2026-12-28T07:01:21Z'
platforms:
- a3
---

# MlaEpilogue 尾部融合的 A3 调优：分档、门界与测量口径

## 适用场景

arch22（DAV_2201 / 220x，Atlas A2/A3）上把“位置编码或逐元素预处理 + 多批 GEMM + 大输出 GEMM”融合成单次 `MIX_AIC_1_2` launch 的算子，在 Atlas A3 上做 kernel 时间调优时使用。只优化单个 GEMM 的场景不适用。

## 任务特征

- 算子形态：`x` BF16 `[T,64,512]`、`sin`/`cos` FP32 `[T,1,1,64]`、`w1` BF16 `[8,4096,1024]`、`w2` BF16 `[5120,8192]`，输出 BF16 `[T,5120]`，`T ∈ [1,131072]`。
- 单次 arch22 MIX launch（AIC:AIV = 1:2）：AIV 做每个 head 最后 64 维的 partial interleave RoPE，AIC 做 8 批 GEMM1 和一次 B 转置 GEMM2。
- 未融合链：`InplacePartialRotaryMul` + `TransposeBatchMatMul` + `MatMulV2` + `TensorMove`。
- 优化对象是 kernel 时间（cold-L2），不含 host 下发。

## 做法

| 手段 | 收益（cold-L2 配对） | 详见 |
| --- | --- | --- |
| GEMM1 的 C 与 GEMM2 的 A 用 NZ 直连 | T=96 −5.98 us、T=1024 −18.64 us、T=4096 −311.10 us | [中间结果 NZ 直连](../../optimizations/mla_epilogue_fusion/intermediate_nz_direct_between_two_gemms.md) |
| 权重 ND→NZ 每调用转换 + 门控 | 门界 481 / 16385；AIC 自转换重叠再 −3.1%~−4.5% | [权重转换门控](../../optimizations/mla_epilogue_fusion/weight_nd_to_nz_per_call_gating.md) |
| 行主 RoPE 任务化 | 端到端 −1.31 us（42 轮，27 胜 15 负）；AIV MTE2 指令 2400→384 | 本卡 |
| GEMM1 N 分核按 128 B 对齐 | MTE2 时间 82 us，对比不对齐的 121 us | 本卡 |
| GEMM2 只切 N、全部 AIC 参与 | 24 AIC 全部参与；按每个 M tile 统计，mode0/2 为 8×224 + 16×208，mode1/3 为 22×224 + 2×96，mode2/3 随 M tile 轮转 N panel；不切 M，因为每个 M tile 都要重读 B | 本卡 |
| GEMM2 stepKa 8→4 | T=131072 −489.6 us（−0.5%，3/0），释放 128 KiB L1 | 本卡 |
| 只读一次的数据绕过 L2 | mode3 对只读一次的 `x` 与 `cos`/`sin` 加 L2 bypass（随 mode3 交付，单项墙钟收益未单独测量） | 本卡 |

分档（TilingKey 编译期特化）：`schMode 0` 小 ND（T ≤ 96）、`1` 大 ND（97 ≤ T < 481）、`3` W1-only NZ（481 ≤ T < 16385）、`2` full-NZ（T ≥ 16385）。`aicNum < 8` 时 fail-closed。

行主 RoPE：每个 AIV 任务处理整行（全部 8 个 group），`cos`/`sin` 每行只载一次；UB 双缓冲峰值不变。

GEMM1 N 分核：`nSplit = aicNum / 8`（24 核 → 3），对齐单元 4×16 元素（128 B），余数全给末核，得到 320/320/384。352/336/336 的切法让非首核的起点落在 64 B 边界上，MTE2 时间约 1.5×。

GEMM2 N 切分按调度档不同（固定提交 `33ed4c96`）：mode0 走 `mla_epilogue_gemm.h` 第 195–221 行的 host 分核（8 核 N224 + 16 核 N208）；mode1/3 走 `mla_epilogue_gemm_large.h` 第 268–281 行的 22×224 + 2×96，mode3 再按第 329–352 行随 M tile 轮转；mode2 走第 303–325 行的 8×224 + 16×208 并随 M tile 轮转。用 T=96、97、481、16385 分别核对四档。

## 实测观测与反例

公开对照（MR !174，35 个形状，3 轮中位，cold-L2）：链/融合几何平均 1.051×，28 个形状融合更快；较慢的是 T=1/768/1536/2048/2304/4096/9216。T=1 为 0.864×：融合 launch 的固定开销大于链省下的部分。

代表形状的 cold-L2 绝对耗时（MR !174，2026-12-01/02 采集于调换入参顺序之前的 kernel，计算逻辑相同）：

| T | 融合 (µs) | 未融合链 (µs) | 链/融合 |
| ---: | ---: | ---: | ---: |
| 1 | 150.426 | 129.965 | 0.8640 |
| 96 | 161.266 | 170.607 | 1.0579 |
| 481 | 429.937 | 478.739 | 1.1135 |
| 1024 | 731.309 | 798.592 | 1.0920 |
| 4096 | 2496.940 | 2447.778 | 0.9803 |
| 16384 | 9720.789 | 10197.108 | 1.0490 |
| 131072 | 79037.047 | 84704.852 | 1.0717 |

逐项优化的配对差是相对上一交付态的，MR 没有公开上一版的绝对耗时，基准脚本也没有随 MR 提交；这两项仍以 Issue #209 的逐例表为出处。

同一协议下被否决的方向：

| 实验 | 结果 |
| --- | --- |
| GEMM1 stepKb 2→4 | 21 轮 0.00 us；MTE2 指令 −24%，但 MTE2 时间与墙钟不变 |
| GEMM1 N 切分 384/384/256 | +2.64 us（0/5 胜） |
| GEMM2 24→20 核 | +4.84 us（19/21 负） |
| RoPE 行布局改为 `[paddedM, 32768]` | +4.06 us（4/5 负）；GEMM1 的 A 行跨度从 8 KiB 变 64 KiB，MTE2 变慢 |
| GEMM2 stepKb 4→2 | T=96 +40.86 us |
| GEMM2 stepKb=8 | 需要 704 KiB，超过 512 KiB L1 |
| 大 S baseM=144 | T=4096 +18.5% |
| 手写 GEMM1 C2 v2 | 正确但 214 us，事件冲突，无收益 |
| `SetL2CacheHint` persist/last | arch22 上是 no-op，只有 `CACHE_MODE_DISABLE` 生效 |
| 手写 stepM=2 | 库不支持，T ≥ 256 结果错 |
| dual-source RoPE | +13.03% |
| all-mode3 的 y 写 bypass | 无稳定胜势 |
| dual L0C | 与 unit-flag 冲突 |

## 验证信号

- （来源平台：Ascend 910_9382；证据等级：tool_observed）cold-L2：每次调用前用 ≥4×L2 的读缓冲冲刷（768 MiB，对应 192 MiB L2）；该平台上 `aclrtDeviceL2CacheFlush` 返回 207000 not support。warm 与 cold 分开记录。
- （来源平台：Ascend 910_9382；证据等级：tool_observed）配对：同输入、同协议 AB/BA 交替；每点 3 轮，门界与小收益候选 21 轮；记录中位、胜负与显著性。
- （来源平台：Ascend 910_9382；证据等级：artifact_verified）正确性：边界档 T=96/97、480/481、16384/16385、131071/131072 与非 16 对齐 T、输出逐位确定性、输入不变性、固定 `out` 身份、无漏写 sentinel；图捕获固定 T 重放；图重放与普通调用交错压力测试（2000 轮，16000 次重放 + 16000 次普通调用，0 不一致）。
- （来源平台：Ascend 910_9382；证据等级：tool_observed）构建身份：每次验收记录 spec 与 kernel `.o` 的 SHA256。

## 迁移到同类算子时的自检清单

- 先用“未融合小算子链 vs 融合 kernel”的 cold-L2 配对基准锁定目标 shape 表；记录逐 shape 胜负，不只看几何平均。
- 有界 shape：小 T 模板边界、权重转换门界上下各 1、非 16 对齐 T、最大 T。
- 共享向量只载一次、按行复用；UB 双缓冲峰值不超预算。
- 中间结果减少 ND↔NZ 往返；非 16 对齐 T 检查 `paddedM`。
- 权重布局转换只在收益覆盖成本时开启；禁止跨调用缓存；外部预打包需单独 API。
- 分核数从平台取，`aicNum` 小于组数时 fail-closed；多档 TilingKey 按实测门界选择，换型号重新验证。
- 跨核同步明确类别（点对点 / 全核 barrier / AIC+AIV），event/flag 成对且回收；AIC 退出前排空 FIX。
- `--cce-auto-sync=off` 下逐条审计同 V 流水线 UB 依赖并插 `PipeBarrier<PIPE_V>`；做交错压力测试。

## 失效边界

- 收益与门界只测了 Atlas A3；A2 共用 arch22 源码并通过数值与图捕获回归，但门界与单项收益需要在 A2 上重测。
- 小 T 的固定开销使融合在 T=1 慢于未融合链。
- 同步与正确性红线见相关知识里的五张排障卡。

## 相关知识

- [`--cce-auto-sync=off` 下缺 `PipeBarrier<PIPE_V>` 的偶发精度错误](../precision/auto_sync_off_missing_pipe_barrier_v.md)
- [CATLASS unit-flag 析构不等待 FIX 写出：核退出前排空流水](../runtime/catlass_unit_flag_fix_not_drained_before_exit.md)
- [CATLASS unit-flag 分支的 l0CEventList 首项未初始化（initcheck 可检出）](../runtime/catlass_unit_flag_l0c_event_list_uninitialized.md)
- [把全核屏障换成本地 PipeBarrier 导致空闲核输出缺失](../runtime/cross_core_barrier_replaced_by_local_pipe_barrier.md)
- [BlockMmad 单次调用的 N 超过 tile 宽度导致挂死（507014）](../runtime/block_mmad_n_wider_than_tile_hang_507014.md)
- [第二次 launch 卡死时排查 event 配平](../runtime/event_credit_not_balanced_second_launch_hang.md)
- [逐行向量 API 开销 → 整 chunk 批量化](../../../../ops/ascendc/runbooks/performance/per_row_vector_api_fixed_overhead_chunk_batch.md)：310B 上逐行调用固定开销的同类观察，机理是每条向量 API 的固定开销，与本卡的行主 RoPE 任务化方向一致。
- [清零主导算子 blockDim 扫描：越多核越慢](../../../../ops/ascendc/runbooks/performance/blockdim_over_sharding_fixed_cost_dominated_slower.md)：310B 上“核越多越慢”的另一种机理（清零主导），与本卡 GEMM2 减核变慢的机理不同。
