---
title: 索引散写类算子按任务网格唯一归属分派，向量化过滤加 GatherMask 压缩
summary: scatter/gather 类算子按输出区间分核时每核要扫描全部 update 判断落点，扫描量被核数放大（40 核即 40 倍）而命中率通常不足四分之一。改按外层块乘内层 tile 的任务网格 grid-stride 分派，每条 update 唯一归属一个 task；过滤链下放向量管线（负索引修正、Compare 等价区间测试、GatherMask 稳定压缩），标量管线只做压缩后的纯写回。
use_when:
  - scatter 类 kernel 耗时与 update 总量乘核数成正比，大 shape 比理论带宽时间慢 2 到 4 个数量级
  - kernel 循环里有读索引算偏移再比区间的标量过滤链，vector pipe 占用接近 0
  - 每批搬运后插 PipeBarrier<PIPE_ALL>，MTE2、向量、标量三管线完全串行
  - 每核拥有输出一段，却重复扫描全部 update 找落点
platforms: [a3]
exec_model: [simd]
scope: [host, kernel]
tags: [domain/tiling, domain/compute-vector, mechanism/core-imbalance, mechanism/pipe-dependency, technique/vectorize-scalar, technique/probe, api/GatherMask, api/Compare, api/DataCopyPad, api/Cast]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_a3/scatter_elements_vector_filter_task_grid.md
---

# 索引散写类算子按任务网格唯一归属分派，向量化过滤加 GatherMask 压缩

## 适用条件

- 按索引散写/散读到输出的算子（scatter 系、gather 系、稀疏乘、one-hot、embedding 更新）：输出可沿非索引轴静态划分任务、索引轴数据相关过滤。机制在 A3（910_93）上以策略形式沉淀，来源未注明 CANN 版本与硬件细目，应用前先在本机小 shape 上对照朴素路径验证。
- 不适用：update 规模极小（数千条以内）且输出巨大的 1-D 场景，复杂 tiling 加双 pass 的固定开销约 60us 可能高于朴素实现约 35us，按规模自适应回退朴素路径；索引与 update 无法按外层、内层静态划分归属的算子（如全局随机重排）；无数据相关过滤的纯连续拷贝。

## 要点

**两种朴素分片都有坑。** 按输出区间分片：每核拥有输出一段，但必须扫描全部 update 判断落点，扫描工作量被核数放大（40 核即 40 倍），命中率通常不足 25%，其余全是过滤开销再乘核数。按 update 分片：每核写任意位置，多核写同一 cache line 不同字节触发 write-back 竞争，部分写入丢失。

**任务网格唯一归属。** 散写地址 = oTargetBase + idx×inner + i，外层块 o 与内层列 i 静态确定归属，只有索引 idx 数据相关。把输出按（外层块 × 内层 tile）摊平成 task 序号做 grid-stride 分派，每个 task 处理一个轴段 × innerTile 列，轴段输出连同落入该段的 update 子集整体搬进 UB 处理；UB 内单写者天然规避多核 cache line 竞争。

```cpp
for (task = blockIdx; task < totalTasks; task += blockNum) { /* grid-stride */ }
```

host 侧 tiling 求解器按 UB 字节预算二分求 axisSegmentRows（x 段约占 70% 预算）与 updateBatchRows；可用「标量同步次数估计改善 3 倍以上才应用」精化。

**过滤链下放向量管线。** 标量只做压缩后的纯写回：负索引 branch-free 修正（sign = min(max(idx,-1),0)，idx += sign×(-axis)）；区间测试用 rel == clamp(rel, 0, segRows-1) 的 Compare(EQ)（int32 Compare 只支持 EQ 时的等价写法）；GatherMask 把命中项稳定压缩成稠密数组（保源序），rel/row/col/update 四路同 mask。压缩后标量循环退化为读偏移写值的 LSU 流水，偏移预折叠由向量乘加完成，8 路展开的 load/op/store 三相分离避免数据相关 UB gather 被逐 lane 串行化。

**正确性红线。**

| 项 | 要求 |
| --- | --- |
| 稳定压缩 | GatherMask 保源序，重复索引的后写覆盖与 reduce 结合顺序才与参考的行主序迭代一致 |
| reduce 去重探针 | 同一 8 路组内出现重复目标偏移时，三相分离丢累计（store 覆盖先前 store）；先做组内重索引探针，检出后退回逐 lane 串行路径 |
| pad lane 投毒 | DataCopyPad 会把对齐尾 lane 填成首元素值（看似合法索引）；向量过滤前预填 INT32_MIN（每段一次加每批 gap lane），否则假命中写出越界 |
| 负索引与宽度 | 修正与参考一致（idx 小于 0 时加 axisSize）；int64 索引 GatherMask 不支持，先 Cast 到 int32（值域须小于 2^31） |
| 初值参与 | reduce 语义含输出初值（include_self）时，先把任务段输出从 GM 搬入再读改写，最后一次性搬出；段内每个目标只有一个写者核，段间无重叠 |
| 低精度累加 | half/bf16 的 reduce 在 fp32 shadow buffer 上做，最后一次性 cast 回；逐元素低精度 cast 差 1 到 2 ulp |
| 事件边方向 | MTE3 到 MTE2（写回完成才能复用 UB）、S 到 V（投毒完成才能过滤）、V 到 S（压缩完成才能标量应用），方向接反即竞态 |

**同步形态。** 全管线 `PipeBarrier<PIPE_ALL>` 替换为方向精确的 HardEvent 边；标量应用不再读原始暂存时，下一批 MTE2 搬运提前发射，与本批标量应用重叠。

## 验证与边界

- 机制在 A3 上以策略形式沉淀，来源含完整实施清单但未注明复测环境；上板前先在小 shape 对照朴素路径验证精度，覆盖重复索引、负索引、非对齐 shape 与各 dtype。
- 性能验收口径：延迟降到带宽量级、耗时不再随核数放大、vector pipe 占用脱离接近 0 的状态；来源给出的瓶颈场景参照是大 shape 比理论带宽慢 2 到 4 个数量级（51s 对 28ms）。
- 超小 update 规模按规模自适应回退朴素路径，回退路径须无精度与性能退化。

## 来源与关联

- 来源：scatter_elements_vector_filter_task_grid.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_a3/`），支持任务网格分派、向量过滤链、tiling 求解与全部正确性红线。
- GatherMask 的过滤压缩与解交织写法见 [GatherMask 做过滤压缩与解交织](../../implementation/compute/gathermask-filter-deinterleave.md)。
- 散写累加的契约（SetAtomicAdd、GM 清零、精度）见 [SetAtomicAdd 散写累加契约](../../implementation/compute/atomic-add-scatter-accumulation-contracts.md)。
- HardEvent 的方向与配对规则见 [HardEvent 按生产者到消费者方向确定](../../implementation/sync-and-pipeline/event-direction-producer-consumer.md)。
