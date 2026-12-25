---
title: 带对齐的 broadcast tiling：合轴加零 stride，再选 UB Broadcast 或 NDDMA
summary: 多输入 broadcast 算子在 host 侧先补维、按广播标记合并相邻轴、把广播轴 stride 置 0，再按最内轴向外第一个放不下 UB 的轴切分。广播方式按场景选：合轴后一维走 128B 对齐的标量广播；多维一般走 GM 到 UB 的 NDDMA 随路广播；尾轴对齐或 NLast 时走 UB Broadcast；超过 5 轴最内 5 轴 NDDMA 加外层循环。
use_when:
  - 多输入逐元素算子各输入 shape 不同，host tiling 要算每个输入的 stride
  - 拿不准随路广播与 UB Broadcast 的分界，尾轴大小或 dtype 对齐是判据
  - 广播维度超过 5，DataCopy 的多维模板编译不过
  - 误用 NDDMA 后 dcache 反复冲刷，性能上不去
platforms: [a2]
exec_model: [simd]
scope: [host, kernel]
tags: [domain/tiling, domain/data-movement, mechanism/dma-stride, mechanism/dma-alignment, technique/align-tile, api/DataCopy, api/Broadcast]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p113_broadcast_aligned_tiling.md
---

# 带对齐的 broadcast tiling：合轴加零 stride，再选 UB Broadcast 或 NDDMA

## 适用条件

- 多输入逐元素算子带广播，各输入 shape 不完全相同。输入输出 shape 完全相同的纯 elementwise 不在此列。
- 配方按 a2 平台的 runbook 来源编写，来源未附上板实测数据；对齐粒度与 NDDMA 轴数上限按来源记载，其他平台使用前先核。
- 标量广播到 UB 的 Brcb 写法与逐行调用的批量化不在本卡，见关联卡片。

## 要点

**host 侧先做三步预处理再算 stride。** 各输入 shape 左侧补 1 到同一秩；从最内轴向外，把 dim 为 1 且输出该轴大于 1 的轴记为广播轴（每个输入占一位，组成 flag 位图），相邻轴 flag 相同就合并成一根轴；广播轴 stride 置 0，其余轴按元素数累乘得 runningStride：

```cpp
for (int i = maxRank - 1; i >= 0; --i) {
    flag[i] = 0;
    for (int j = 0; j < inputNum; ++j) {
        if (shapes[j][i] == 1 && outShape[i] > 1) flag[i] |= (1 << j);
    }
    if (i < maxRank - 1 && flag[i] == flag[i + 1]) {
        collapsedDims[i] *= collapsedDims[i + 1];   // 合并相邻同 flag 轴
    }
    strides[j][i] = (shapes[j][i] == 1 && outShape[i] > 1) ? 0 : runningStride;
    runningStride *= collapsedDims[i];
}
```

补维这步不能省，否则 flag 位图错位，合轴结果就错。

**UB 切分轴从最内轴向外找。** 从尾轴向头累乘元素数，第一个超过 maxElemNum（UB 可容纳元素数）的轴就是 ubSplitAxis。

**广播方式按场景选。**

| 场景 | 方式 | 对齐要求 |
| --- | --- | --- |
| 合轴后只剩一维，可能含标量输入 | 标量广播（Adds、Muls 一类） | 128B |
| 多维，NLast 且尾轴大，或 INT8/FP16/BF16 尾轴 32B 对齐 | UB Broadcast API | 尾轴 32B |
| 多维一般场景 | GM 到 UB 的 NDDMA 随路广播 | 256B |
| 轴数超过 5 | 最内 5 轴 NDDMA，外层 for 循环 | 256B |

超过 5 轴时 `DataCopy<T, 5, config>` 处理最内 5 轴，偏移随外层循环变化；不拆分会编译失败。

**已知陷阱。** 广播轴 stride 未置 0 会读到错误位置；NLast 场景误用 NDDMA，dcache 被反复冲刷；UB Broadcast 的对齐条件不满足时性能下降甚至结果异常。

## 验证与边界

- 配方来自 a2 平台的 runbook，标记 stable，但文件未附上板实测与性能数字；一维 128B、多维 256B 的对齐粒度与 NDDMA 5 轴上限均按来源记载，属机制与约束层结论。
- 合轴与零 stride 是机制层算法，具体 shape 下 ubSplitAxis 与性能收益要按实际测。
- 标量广播的向量化和 UB 内广播的更细写法见关联卡片。

## 来源与关联

- 来源：p113_broadcast_aligned_tiling.md（contrib/ascendc/runbooks/performance/），支持补维合轴、stride 置 0、广播方式选择表与陷阱清单。
- NDDMA 的随路广播与填充细节、srcStride=0 的越界反例见 [NDDMA 的非对齐尾轴填充、随路广播，srcStride=0 越界与用 1D 循环替代的失败](../data-movement/nddma-config-padding-broadcast.md)。
- 向量 API 基址与切片的 32B 对齐约束见 [向量 API 基址与切片须 32B 对齐：errcode 340 与整向量读越界](../../debugging/runtime-faults/err-507035-vector-32b-align.md)。
