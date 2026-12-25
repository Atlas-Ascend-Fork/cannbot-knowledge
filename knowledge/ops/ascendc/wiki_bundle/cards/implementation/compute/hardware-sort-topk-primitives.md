---
title: 硬件排序与 TopK 高阶 API 替代标量排序、逐次选择
summary: 冒泡、选择排序或逐次 ReduceMax 选 top-k 慢时，910B 用 Sort32/MrgSort 硬件 bitonic 排序，repeat 按数据块数而不是行数；950 上 bf16 的 k 选择必须用 AscendC::TopK 的 RADIX_SELECT 算法，MERGE_SORT 不支持 bf16。手写分块 Sort 加标量归并实测比硬件路径慢约 5 倍。
use_when:
  - 热点里有 for 套 for 的比较交换，或每轮扫全表找最大值再屏蔽的选择循环
  - k 选择写成逐次 ReduceMax 加屏蔽，同步握手开销把收益吃光
  - bf16 输入的 TopK 用 MERGE_SORT 算法跑不出结果
  - profiling 显示 aiv_scalar_ratio 接近 0.9 而 HBM 利用率很低
platforms: [a2, 950]
exec_model: [simd]
scope: [kernel]
tags: [domain/compute-vector, mechanism/scalar-bound, mechanism/platform-capability, api/Sort, api/Sort32, api/MrgSort, api/CreateVecIndex, api/Negate, api/TopK, api/TopKTilingFunc, api/GetTopKMaxMinTmpSize]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p96_hardware_sort_replacement.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p96_hardware_sort_replacement.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/p_p85_ascendc_topk_adv_api_primitive_use_this_instead.md
---

# 硬件排序与 TopK 高阶 API 替代标量排序、逐次选择

## 适用条件

- 910B（a2）上的 Sort32/MrgSort/Extract 硬件 bitonic 排序经排序与 TopK 两轮调优实测；950 上的 AscendC::TopK 高阶 API 在 Ascend950PR、CANN 9.0.0 实测。
- 排序维度固定不超过 8 且执行次数极少时不值得改，标量开销占比太小；只需要 top-1 时用带索引的硬件归约更省，见来源与关联。
- 不覆盖跨核的多核排序归并；`Sort` 支持的 dtype 以所用版本 API 文档为准。

## 要点

**判别。** 三类反模式：嵌套循环比较交换（冒泡、选择排序）、每轮扫全表找最大再屏蔽的 selection topK（O(n×k)）、逐次 ReduceMax 选 k。逐次 ReduceMax 方案有实测负结果：握手开销大，收益为负，应转硬件排序路线。950 上自写 k 选择的判别信号是 `aiv_scalar_ratio` 接近 0.9 而 HBM 利用率很低：流水被标量归并卡住，算力与带宽都没用上。

**910B 硬件排序。** `Sort<T, true>(dst, src, index, tmp, repeat)` 的参数语义：

- `repeat = totalElements / 64`，64 是硬件数据块大小，不是行数；不整除要 pad 到 64 的倍数。
- `true` 表示同步把排序后索引写进 index buffer；index 必须 uint32_t 且元素数与数据相同，索引指向排序前位置。
- buffer 需求：数据两份（源加目标）、uint32 索引一份、float 临时一份，后两者与元素数同规模。
- 硬件只做升序：降序用 `Negate`、Sort、再 `Negate` 三步实现；pad 值用 +∞（1e38f）升序沉底，防止挤占有效元素的位置。
- `MrgSort` 一次只合并两个已排序序列，多于两个要多轮两两合并；`CreateVecIndex` 每次 launch 只调一次。
- 组织方式：rowLength 不超过 32 的多行打包成 `Sort32(repeat=B)` 共享一次屏障（2 到 6 倍）；长行先 tile 内 Sort，再跨 tile MrgSort。预期收益：n 不小于 4096 时对 O(n²) 标量实现 100 到 2000 倍，n 在 32 到 256 之间 2 到 10 倍。

**950 的 k 选择直接用高阶 API。** dtype 决定算法：`RADIX_SELECT` 支持 int 全系、half、float、bf16；`MERGE_SORT` 只支持 half 与 float，没有 bf16。bf16 热路径必须选 RADIX_SELECT；fp16 与 fp32 两种算法性能互有胜负，都要测。host 侧先用 `GetTopKMaxMinTmpSize` 求 tmp 大小，再配 tiling：

```cpp
TopKConfig cfg{ TopKAlgo::RADIX_SELECT, TopKOrder::LARGEST, true };
TopKTilingFunc(platform, innerN, outterB, k_runtime, sizeof(T), false,
               TopKMode::TOPK_NORMAL, true, cfg, tiling);
```

kernel 侧一条调用完成选择加排序：

```cpp
AscendC::TopK<T, false, false, false, TopKMode::TOPK_NORMAL, cfg>(
    sortedVal, sortedIdx, srcVal, dummyIdx, finishLocal, tmpLocal, k_runtime, tiling, info, true);
```

**反模式对照。** 950PR 上 bf16 [N=65536, k=1024] 的实测：每块 2048 分块 `Sort` 加标量双指针归并的自写实现，aiv_scalar_ratio=0.898，1024us/行；CANN 内部 Sort 核同 shape 实测 aiv_vec_ratio=0.721、204us/行，快约 5 倍，两者总差距约 3.35 倍且确认可以收回。这个 API 内部走 vec 流水绑定的归并原语，标量归并的串行相位不存在。

**确定性边界。** RADIX_SELECT 对并列值有自己的 tie-break 顺序，确定性有硬要求的算子上板前先跑 5 次重复的确定性检查再采纳。

## 验证与边界

- 实测：910B 上 NMS 用 Sort32 替代 O(M²) 冒泡（关键贡献项，geomean 11.25x）；TopK 从 0.66x 修到 4.08x。950PR（CANN 9.0.0）上 [65536,1024] bf16 确认 3.35 倍差距可收回。
- 把 repeat 当行数会让 Sort32 输出顺序错；pad 值选错会把有效元素挤出目标区间。
- MERGE_SORT 不支持 bf16 是当前支持矩阵的结论，换 CANN 版本先复核；`Sort` 自带的 RADIX_SORT 选项与 `TopK` 的 RADIX_SELECT 是不同 API 路径，行为不互相推断。
- 排序后索引指向排序前位置，不能当排序后下标用。

## 来源与关联

- 来源：p96_hardware_sort_replacement.md（`contrib/ascendc/runbooks/performance/`，与 `contrib/ascendc/optimizations/evolution_strategies/cards/` 下的同名卡），支持 Sort32 参数语义、Negate 降序、buffer 需求与收益数据；p_p85_ascendc_topk_adv_api_primitive_use_this_instead.md（`ops/ascendc/optimizations/`），支持高阶 API 的算法选型矩阵、反模式对照与确定性边界。
- 只需要 top-1 时用带首达索引的归约替代排序，见[950 RegBase 的 datablock 归约与带索引的 ReduceMax](regbase-datablock-reduce-calindex.md)；含 NaN 输入时索引归约返回无效索引的反例见[含 NaN 输入时 ReduceMax(calIndex) 返回无效索引](../../debugging/runtime-faults/argmax-nan-calindex-invalid-index.md)；TopK 的 tiling 结构如何内嵌进 TilingData 见[TilingData 内嵌高阶 API 的 tiling 结构](../tiling-and-launch/tilingdata-embed-api-structs.md)。
