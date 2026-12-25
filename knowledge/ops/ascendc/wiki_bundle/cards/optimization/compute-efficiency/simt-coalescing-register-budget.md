---
title: SIMT 性能三处先查：Warp 内地址连续、线程数配寄存器、原子操作分层
summary: SIMT kernel 慢时先查三处：Warp 内相邻线程在同一条访存指令上的 GM 地址是否连续（单个线程内部连续没有用）；__launch_bounds__ 的最大线程数压低寄存器配额导致溢出到栈；原子更新集中在同一地址排队。访存改线性切分或 UB 中转，溢出降线程档位，原子先 UB 分块归约再汇总 GM。
use_when:
  - gather、转置、scatter 这类 SIMT 算子耗时是带宽预期的好几倍
  - --cce-res-usage 显示 Stack size 大于 0，寄存器用满上限
  - 全部线程对同一个 GM 计数器 asc_atomic_add，Task Duration 到百微秒级
  - 想给 kernel 选线程数，不清楚寄存器配额怎么随线程数变
platforms: [950]
exec_model: [simt]
scope: [kernel]
tags: [domain/compute-simt, domain/data-movement, symptom/perf-regression, mechanism/bandwidth-bound, mechanism/register-residency, technique/batch-copy, technique/keep-resident, api/launch_bounds, api/asc_atomic_add, api/ubuf, api/asc_syncthreads, tool/bisheng]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/operator_practice/simt_operator_optimization/memory_access/memory_access_merge.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/operator_practice/simt_operator_optimization/execution_config/thread_count_register_overflow.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/operator_practice/simt_operator_optimization/instruction_optimization/atomic_instruction_optimization.md
---

# SIMT 性能三处先查：Warp 内地址连续、线程数配寄存器、原子操作分层

## 适用条件

- `__simt_vf__` SIMT 编程模式 kernel 的性能问题，覆盖访存合并、线程数与寄存器配额、原子操作三类。原子与寄存器数据在 Ascend 950PR 上用 msOpProf 采集（Task Duration 口径）；访存合并样例来源未注明采集平台，按 SIMT 机制理解。
- 不覆盖 SIMD 与 RegBase 写法的带宽或发射问题，不覆盖正确性错误。寄存器配额表来自编译器行为说明，跨平台差异未逐项验证。

## 要点

**访存合并看 Warp，不看单线程。** SIMT 下硬件把同一 Warp 内相邻线程在同一条访存指令上的连续 GM 地址合并请求；地址跨行或离散就合并不了。单个线程内部连续递增没有用：按行分线程的 gather 写法每线程处理一整行，Warp 内相邻线程访问不同行，实测 Task Duration 4886.076us、aiv_vec_ratio 0.999。改法是把输出按一维线性地址切分、grid-stride 循环，让同一次迭代里 Warp 内相邻线程的 idx 连续：

```cpp
uint32_t start = blockIdx.x * blockDim.x + threadIdx.x;
uint32_t stride = blockDim.x * gridDim.x;
for (uint32_t idx = start; idx < output_total_size; idx += stride) {
  uint32_t out_row = idx / in_width;
  uint32_t out_col = idx - out_row * in_width;
  gather_output[idx] = input[index[out_row] * in_width + out_col];
}
```

同一迭代内相邻线程落在同一输出行、同一个 index 行、列连续，读写两侧都能合并；单线程跨迭代是跳跃的，这没有关系，收益来自 Warp 维度。线程块按输出总量配置：threads_per_block 取 min(output_total_size, MAX_THREAD_COUNT)，blocks 超过 GetCoreNumAiv 时封顶、线程数回到 MAX_THREAD_COUNT。同一用例实测降到 866.103us，下降约 82.3%。

**布局变换用 UB 中转。** 转置、重排这类单靠切分保不住两侧连续的场景，把 32x32 tile 先连续读进 UB（__ubuf__ 数组），asc_syncthreads() 之后按转置方向读 UB、沿输出行方向连续写回 GM：

```cpp
__ubuf__ float tile[TILES_PER_BLOCK][TILE_DIM][TILE_DIM];
tile[local_tile][ty][tx] = input[x_index + y_index * width];
asc_syncthreads();
output[x_index + y_index * height] = tile[local_tile][tx][ty];
```

1024x1024 float 转置实测 36.337us 降到 28.190us，下降 22.4%：GM 写合并的收益超过一次中转加线程同步的开销。

**线程数决定寄存器配额，溢出查 Stack size。** __launch_bounds__(N) 声明的最大线程数决定每线程可用寄存器个数：

| 最大线程数 | 每线程寄存器 |
| --- | --- |
| 1025 到 2048 | 16 |
| 513 到 1024 | 32 |
| 257 到 512 | 64 |
| 1 到 256 | 127 |

不配置时默认按 1024 线程、32 个寄存器。单线程需求超过配额的中间数据溢出到栈，栈位于 Global Memory。判别用 --cce-res-usage 编译：

```
[BISHENG] Function properties for ...: Stack size: 32 bytes, Used register number: 32
```

Stack size 大于 0 即存在溢出。处理是按上表选一档能满足单线程需求的线程数写进 __launch_bounds__。实测 sincos 算子（sincosf 的需求超 32 个寄存器）配 __launch_bounds__(512) 后 Stack size 为 0、用 48 个寄存器，Task Duration 102.47us 降到 96.22us（降 6.1%），DCache Read Vector 从 640 降到 512、Write Vector 从 768 降到 256，溢出消除直接体现在这两项计数上。经验档位：需求超过 32 个寄存器（如 sincos）配 512 线程，不超过 32 个配 1024 线程。

**原子操作按三层递减。** 原子操作完整执行读旧值、算新值、写回三步，同一地址只能排队依次执行，耗时由排队次数与单条开销共同决定。优化按优先级：

1. 分层归约迁到 UB。UB 是线程块私有存储（总量 256KB），先在块内私有直方图上原子累加，asc_syncthreads 后每个桶汇总一次到 GM。直方图样例（262144 字节输入、256 桶、64 块乘 2048 线程）：GM 全局累加 424.22us，UB 分块 7.95us，约 53 倍。收益两重叠加：单次原子延迟降低；每地址排队从全局 1024 次缩到块内 16 次，块间 UB 原子互不竞争。归约目标放不进 UB 时改部分归约或分段处理。
2. 非必要不接收返回值。不使用返回值时编译器生成开销更低的原子指令：GM 上 421.59us 降到 159.88us（2.64 倍），UB 上 3.17us 降到 2.76us。该优化与类型有关：int32_t 显著（110.95us 降到 1.89us），int64_t 无差异（54.28 对 58.46us），收益主要体现在 int32_t。
3. 必须在 GM 上执行时分散目标地址。GM 原子经 L2 Cache 处理，以 128B Sector 为粒度，地址集中在一个 Sector 内效率低：32 个 int32 目标从连续（target_stride=1，覆盖 1 个 Sector）改成间隔 128B（target_stride=32，覆盖 32 个 Sector），2164.72us 降到 80.17us，约 27 倍。UB 原子不适用此条。Sector 覆盖数由字节间隔决定，评估类型位宽开销时要与 Sector 分布分开归因。

## 验证与边界

- 实测（Ascend 950PR，msOpProf，Task Duration 口径，CANN 版本来源未注明）：访存合并 gather 下降 82.3%、转置 UB 中转下降 22.4%；寄存器档位 sincos 下降 6.1% 且 DCache 计数下降；原子三层各自成对实测（约 53 倍、2.64 倍、27 倍），每组对照只改一个属性。
- 推断：访存合并样例的采集平台来源未注明；寄存器配额表的跨平台一致性未逐项验证。
- 失效条件：UB 中转的同步开销在 tile 很小时可能超过写合并收益；寄存器需求低于配额时放宽线程档没有收益；UB 分层归约要求局部结果放得进 UB；返回值优化对 int64_t 无效；GM 地址分散只解决 Sector 集中，不解决同一地址排队。

## 来源与关联

- 来源：memory_access_merge.md（`ops/ascendc/guides/operator_practice/simt_operator_optimization/memory_access/`），支持 Warp 连续判别、线性切分与 UB 中转配方；thread_count_register_overflow.md（同目录 execution_config/），支持寄存器配额表与 --cce-res-usage 判别；atomic_instruction_optimization.md（同目录 instruction_optimization/），支持原子分层、返回值与 Sector 分散三层配方。
- SIMD 侧的原子累加契约见[原子加散射累加契约](../../implementation/compute/atomic-add-scatter-accumulation-contracts.md)。
- SIMT 写后 MTE 读与共享 UB 可见性见[SIMT 到 MTE 可见性与共享 UB 同步](../../implementation/sync-and-pipeline/simt-mte-shared-ub-sync.md)。
- SIMD 与 SIMT 的选型边界见[SIMD 与 SIMT 的选型](../../implementation/compute/simd-vs-simt-selection.md)。
