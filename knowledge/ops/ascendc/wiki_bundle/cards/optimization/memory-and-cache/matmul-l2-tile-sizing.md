---
title: Matmul 的 L2 级 tiling：单 tile 工作集不超过 L2 一半，calOrder 按长短边选复用方向
summary: 大矩阵乘顺序下发全部 base 块时，A、B 子块在 L2 里被后续 tile 反复挤出，MTE2 重读。host 侧用 L2cacheTilePara 加一级切分，单个 L2 tile 的工作集 mTileBlock 乘 nTileBlock 乘 dtypeSize 不超过 L2 容量一半；M 远大于 N 用 ROW_FIRST 复用 A 行，反之 COL_FIRST；小算子退化为不切分。
use_when:
  - mte2 实际搬运字节数远大于矩阵本身大小，调双缓冲和 burst 都压不下来
  - host tiling 只有 Block 与 BaseBlock 两级，L2cacheTilePara 未启用或恒为 1
  - 不确定 mTileBlock、nTileBlock 取多大，calOrder 选 ROW_FIRST 还是 COL_FIRST
platforms: [a2]
exec_model: [cube]
scope: [host]
tags: [domain/tiling, domain/compute-cube, symptom/perf-regression, mechanism/cache-thrashing, technique/align-tile, api/L2cacheTilePara, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p105_matmul_l2_cache_tile_sizing.md
---

# Matmul 的 L2 级 tiling：单 tile 工作集不超过 L2 一半，calOrder 按长短边选复用方向

## 适用条件

- 大矩阵乘：base 块数量多，一次性顺序下发时 A、B 子块在 L2 中被后续 tile 反复挤出，MTE2 从 GM 重读同一批数据。host tiling 当前只有 Block 与 BaseBlock 两级，或 `L2cacheTilePara` 未启用。
- 机制与写法来自 a2 平台的 tiling 设计参考，收益没有附实测数字，采纳前自行 A/B；L2 容量常量按实际平台取值。
- 不覆盖输入矩阵本身远小于 L2、没有重读问题的小算子；也不改变 Block 级的分核逻辑。

## 要点

**判别：先确认是 L2 重读而不是带宽上限。** msprof 里 mte2 偏高、且搬运字节数明显大于矩阵实际大小，说明同一批 A、B 数据被多次从 GM 重读；成因是顺序遍历让 base 块之间的 A 行、B 列在 L2 里活不过一个 tile 的周期。字节数对得上、带宽顶到上限的，是另一类问题，加切分没有收益。

**加一级 L2 切分。** 把 M、N 方向分成若干 L2 tile，每个 L2 tile 内的 base 块共享 L2 中的 A 行与 B 列；单个 L2 tile 的工作集 `mTileBlock * nTileBlock * dtypeSize` 不超过 L2 容量的一半：

```cpp
constexpr uint32_t L2_SIZE = 2 * 1024 * 1024;  // 以实际平台为准
L2cacheTilePara l2Para{};
if (M * N * dtypeSize > L2_SIZE / 2) {
    l2Para.mTileCntL2 = ceil(mTotalCnt, l2Para.mTileBlock);
    l2Para.nTileCntL2 = ceil(nTotalCnt, l2Para.nTileBlock);
    // 让单个 L2 tile 的 base 块 footprint 约等于 L2/2
} else {
    l2Para.mTileCntL2 = 1;
    l2Para.nTileCntL2 = 1;
}
l2Para.calOrder = (M >= N) ? ROW_FIRST : COL_FIRST;
```

**遍历顺序按长短边选。** M 远大于 N 时选 `ROW_FIRST`，让同一批 A 行留在 L2 里被多个 base 块复用；N 远大于 M 时选 `COL_FIRST` 复用 B 列。serpentine 蛇形遍历可以继续用，`calOrder` 只决定优先维度，两者不冲突。

**派生计数与分核的关系。** `mCnt = ceil(mTotalCnt, mTileCntL2)`，`nCnt = ceil(nTotalCnt, nTileCntL2)`，`totalTileCnt = mCnt * nCnt`；Block 级仍按 `totalTileCnt` 分配核，L2 级只改变遍历顺序，不动核数。

**四个常见错法。** 小算子仍启用 L2 切分，白付调度开销，先做容量判断再决定切不切；`mTileBlock`、`nTileBlock` 没有对齐到 base 块的整数倍，L2 tile 边界的尾块处理出错；footprint 只算矩阵字节、没算双缓冲与 L1 占用，实际可用容量比 L2_SIZE 的一半更小，工作集要再收一档；容量判断用了错误的 L2_SIZE 常量，抄别的平台取值直接失真。

## 验证与边界

- 来源只给出机制与 tiling 写法，没有实测收益数字；采纳前用同 shape 的 A/B 测量确认 mte2 重读消失、总耗时下降。
- L2_SIZE 示例值 2MB 来自来源注释，明确标注以实际平台为准；容量 guard 取一半是设计参考，双缓冲与 L1 占用使有效容量更小。
- 失效条件：算子规模小于阈值时不切分；`calOrder` 与实际形状不匹配（M、N 接近时两个方向差别不大）时收益有限。

## 来源与关联

- 来源：p105_matmul_l2_cache_tile_sizing.md（`contrib/ascendc/optimizations/evolution_strategies/cards/`），支持 L2 级切分的容量 guard、calOrder 选择与四个错法。
- 单核层 mte2 瓶颈的判定规则见 [单核层瓶颈判定](../profiling/single-core-bound-classification.md)。
- L2 hint 的方向选择见 [SetL2CacheHint 按场景选方向](l2-cache-hints.md)。
- 切分与多核负载的机制总览见 [切分与多核负载机制](../tiling-and-dispatch/ascendc-tiling-mechanisms.md)。
