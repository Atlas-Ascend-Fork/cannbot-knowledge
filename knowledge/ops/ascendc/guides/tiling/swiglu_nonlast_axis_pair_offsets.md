---
type: Guide
title: SwiGLU 非末轴切分的配对地址
description: 用非末轴算例确定门控输入与输出偏移、复用时机，并区分 RotaryMul 的半区和偶奇配对。
tags:
- task.implementation
- topic.activation
- topic.implementation.tiling
status: stable
sources:
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/e5e95d15403190acff21cd092e65c2b0f75f661f/skills/ascend-op-workflow/references/tiling-knowledge/common/operator-patterns.md
  role: primary
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/fc33fed50c87891c5115af1314e7b0a83067d708/skills/ascend-op-workflow/references/tiling/operator-patterns.md
  role: supporting
created_at: '2026-11-26T06:39:58Z'
updated_at: '2026-11-28T01:13:56Z'
platforms:
- agnostic
---

# SwiGLU 非末轴切分的配对地址

地址推导以指定的配对方式、形状和布局为前提。具体 SiLU 重载与就地复用条件按目标实现核对。

## 单输入门控的两路地址

按单输入沿 `dim` 等分为前半 `a` 与后半 `b` 的合同，先归一化轴并确认该轴长度为偶数。将紧凑输入拆成 `[outer,2*s,inner]`，前后轴乘积分别得到 `outer`、`inner`。输出形状是 `[outer,s,inner]`。对 `0≤o<outer,0≤j<s,0≤k<inner`，以下均按元素计。

```text
a   = (o*(2*s) + j)*inner + k
b   = a + s*inner
out = (o*s + j)*inner + k
```

输入 `[2,6,4]` 沿长度 6 的轴对半时，`s=3,inner=4`。取 `o=1,j=1,k=2`，应读元素 30 和 42，写到紧凑输出元素 18。以 `y=silu(a)*b`、`beta=1` 为例，两输入分别为 2、−1 时输出约为 −1.7616。互换两半会得到约 −0.5379。取值明显不同的两半可检出门和值颠倒。

尾轴时 `inner=1`，在同一 outer 内，两半可分别按连续的 `j` 段搬入。非末轴时，固定 `(o,j)` 的 `inner` 段仍连续，跨 `j` 或 `o` 要按上式重新确定对应起点。在两路上沿同一个有效范围切 tile，保留 SiLU 中间舍入、beta 和最后的乘法。非紧凑张量用各自的真实 stride，显式双输入和交错门控按各自规格计算。[SwiGLU 双分支语义与 API 临时空间](../vector/swiglu_two_branches_and_api_scratch.md)

## 两半何时可以复用

在一块内，门值、乘数和所选 SiLU 实现的临时空间须同时满足容量和消费顺序。若把中间值写回 `a` 的槽，要求旧 `a` 的最后一个使用者已结束且重载允许重叠。若输入和压紧的输出在 GM 共用起点，还要检查其他核的未读输入。紧凑输入 `[2,4]` 沿末轴对半，第二行的输出写在元素 2、3，恰是第一行尚可能读取的 `b`。只有建立跨块读写顺序或使用独立输出空间，两个行任务才能安全交接。[物理槽与异步访问生命周期](shape_tile_resource_lifetime_and_dma.md)

## RotaryMul 的配对方式

给定系数 `r1,r2` 且合同指定 `y=x*r1+rot(x)*r2` 时，先核对旋转维、系数广播和两路系数的位置。对偶数长度 `2m` 的有效旋转区，half 模式用前后半区配对，`rot(x)[j]=-x[j+m]`、`rot(x)[j+m]=x[j]`。interleave 模式用相邻偶奇配对，`rot(x)[2j]=-x[2j+1]`、`rot(x)[2j+1]=x[2j]`。两式中 `0≤j<m`。例如输入 `[1,2,3,4]` 分别得到 `[-3,-4,1,2]` 与 `[-2,1,-4,3]`。已有的系数直接按合同使用，计算成本包含其搬运、两次乘法与相加。部分旋转、系数生成和就地输出另按相应变体推导。

将 head 作为独立任务需同时满足输入、系数和输出的映射。例如逻辑 `[token,head,rotDim]=[1,64,128]` 有 64 个独立 head 可分工，系数驻留按每核及实际广播域计。核内多个 tile 仍须取齐同一对的两个元素。[Vector 算子的独立任务与工作集](vector_shape_strategy_selection.md)
