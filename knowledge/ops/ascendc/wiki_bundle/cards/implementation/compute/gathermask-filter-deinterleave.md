---
title: GatherMask 两用：固定间隔解交织与命中压缩，标量只处理压缩后的命中
summary: 从连续 tensor 按固定间隔取元素（RoPE 奇偶分拆、解交织）时，两条 GatherMask 替代整段 GetValue/SetValue 循环。扫描大量索引、命中稀疏的场景，把判命中改成 int32 向量链，再用 GatherMask 把命中项压成连续 run，标量只处理命中，扫描开销可压掉一到两个量级。
use_when:
  - 循环体成对出现 dst.SetValue(i, src.GetValue(base + 2*i)) 这类固定步长取数
  - 热点循环逐元素读索引判命中，命中才做一次读改写，命中率低于两成
  - profiling 的 SCALAR pipe 占比超过 30%，但计算只是范围比较加命中后的更新
  - GatherMask 后续指令读到旧值，或偶数位奇数位顺序颠倒
platforms: [a2, a3]
exec_model: [simd]
scope: [kernel]
tags: [domain/compute-vector, mechanism/scalar-bound, mechanism/repeat-mask, technique/vectorize-scalar, api/GatherMask, api/GetValue, api/SetValue, api/Compare, api/SyncVectorToScalar, api/PipeBarrier]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_a3/vector_filter_gathermask_compaction.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p100_gathermask_replacement.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p100_gathermask_replacement.md
---

# GatherMask 两用：固定间隔解交织与命中压缩，标量只处理压缩后的命中

## 适用条件

- 两个场景都有上板实测：固定间隔解交织（RoPE 奇偶分拆）在 910B（a2）验证；int32 向量判命中加 GatherMask 命中压缩在 A3 验证。GatherMask 参数约束与坑表两平台一致。
- 解交织要求取数间隔固定；数据量小于 64 时收益递减，保留标量写法。命中压缩要求命中率低且命中后的读改写只能标量做（无随机写向量指令的平台）；命中率接近 100% 时压缩没有收益。
- 不覆盖按任意索引乱序取数的 Gather/VGather，也不覆盖 dst 与 src 重叠且无法切片拆分的布局；int64 索引没有 GatherMask 支持，先 Cast 到 int32 或回退标量。

## 要点

**解交织：两条指令替代两段 SetValue/GetValue 循环。** 循环里按 `GetValue(基址 + k*i)` 固定步长取数再 SetValue 时改成 GatherMask：

```cpp
uint64_t rsvdCnt = 0;
LocalTensor<float> ropeSrc = kvF32[rms_size_];   // 零拷贝偏移视图，offset 是元素偏移
// 偶数位：deinterleave=1 连续取
GatherMask(kF32, ropeSrc, static_cast<uint8_t>(1), true,
           static_cast<uint32_t>(rope_size_), {1, 1, 8, 0}, rsvdCnt);
// 奇数位：deinterleave=2 隔 1 取 1，写入 kF32[half]
GatherMask(kF32[half], ropeSrc, static_cast<uint8_t>(2), true,
           static_cast<uint32_t>(rope_size_), {1, 1, 8, 0}, rsvdCnt);
PipeBarrier<PIPE_V>();
```

参数四条硬约束：deinterleave 是 uint8_t，传 int 字面量要显式 cast，否则模板匹配失败；rsvdCnt 声明为 uint64_t 并初始化为 0；count 传元素总数，传 half 会越界；GatherMask 后加 `PipeBarrier<PIPE_V>()`，否则后续指令读到旧值。偶数位用 deinterleave=1（连续取），奇数位用 deinterleave=2（隔 1 取 1），间隔取 4 时传 4，搭配反了顺序就颠倒。repeatMaskParams 常用 `{1, 1, 8, 0}`。元素数 128 以上预期 5 到 20 倍。

**命中压缩：判命中向量化，标量只付命中成本。** 热点循环逐元素执行"读索引，标量判命中（负索引修正、范围比较），命中才读改写"时，每个元素都在付标量判命中的成本。判命中本身不需要标量，int32 向量一条指令处理 128 lanes：

1. 负索引修正，无分支：`sign = min(max(idx, -1), 0); idx += sign * (-axisSize)`；
2. 相对化加范围检查：`rel = idx - segStart; valid = (rel == clamp(rel, 0, segRows - 1))`。A3 上 int32 的 Compare 只有 EQ，范围检查用 clamp 等价实现，不能直接用 LT/GT；Select 只支持 half/float，所以负索引修正也用算术写法；
3. `Compare` 产出每元素 1 bit 的 mask；
4. `GatherMask` 按 mask 把命中的 rel 地址、行号、更新值分别压成连续 run，`rsvdCnt` 返回命中数；
5. 标量循环只遍历 rsvdCnt 个命中做读改写。

扫描 524K 索引而命中仅 22K 时，判命中全标量是毫秒级；判命中向量化后整趟扫描约 10us，标量只付命中成本，扫描开销压掉 10 到 100 倍。

**四条正确性红线。** mask 与值必须同一 lane 序：索引与更新值的 staging 行步长不同时，同一 mask 位对不到对应更新元素，此时不得用同一 mask 压更新值，回退按行号标量 gather。批尾 padding lane 必须毒化：用 INT32_MIN 填充 padding 索引，保证 clamp 后不命中，不毒化会把 DataCopyPad 补齐区的脏数据压进结果。重复索引语义：GatherMask 是保持源序的稳定压缩，同一目标多次出现的后写覆盖或累加顺序须与原标量循环一致，组内重复要先探测。压缩结果被标量读之前须 `SyncVectorToScalar`（或对应事件），否则读到未完成数据。

## 验证与边界

- 实测：910B 上 RoPE 奇偶分拆用两条 GatherMask 替代 2×half 次标量取数；A3 的 scatter 算子配合任务归属改造，把 11ms 的主循环压到 500us 以内。
- 命中率接近 100% 时压缩无收益且增加向量开销；无索引语义的规整搬运不适用；int64 不 Cast 就只能走标量路径。
- dst 两段必须不重叠，第二段从 dst[half] 开始；源视图偏移按元素数计，按字节算会取错数据。
- padding 毒化的前提是批尾确有 DataCopyPad 补齐区且其值可控，换搬运方式后重新确认批尾 lane 的取值。

## 来源与关联

- 来源：vector_filter_gathermask_compaction.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_a3/`），支持命中压缩链路、int32 Compare 仅 EQ、正确性红线与收益模型；p100_gathermask_replacement.md（`contrib/ascendc/runbooks/performance/`，与 `contrib/ascendc/optimizations/evolution_strategies/cards/` 下的同名卡），支持解交织参数表、坑表与收益区间。
- 标量循环改写的整体框架见[逐元素标量循环改向量指令](scalar-loops-vector-ops.md)；散写类算子的任务归属配合同一套压缩见[索引散写类算子的任务网格唯一归属分派](../../optimization/tiling-and-dispatch/scatter-task-ownership-vec.md)；跨步取数的超集读法见[跨步取数先读超集窗口再用向量 Gather 压实](../../optimization/memory-and-cache/strided-gather-read-superset-window.md)；Gather 类 API 的 offset 越界读见[Gather 按整条 256B 读 offset 张量导致越界](../../debugging/runtime-faults/err-507035-gather-256b-overread.md)。
