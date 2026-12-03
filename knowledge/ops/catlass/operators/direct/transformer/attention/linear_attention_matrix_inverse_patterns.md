---
type: Operator
title: Linear Attention 单位下三角矩阵块逆
description: chunk 线性注意力的对角叶子递推、两层块乘、head 共享关系及 gate 舍入边界。
tags:
- task.design
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/linear-attention/matrix-inverse-patterns.md
  role: primary
- resource: https://gitcode.com/cann/cannbot-skills/blob/4950cbd7c45e0d44cb8ec52598edf53cdc7f16ca/ops/catlass-linear-attention-workflow/references/matrix-inverse-patterns.md
  role: supporting
created_at: '2026-09-18T00:00:00Z'
updated_at: '2026-11-17T07:28:29Z'
platforms:
- a2
- a3
- '950'
verified:
- by: process:architecture-separation-source-check
  at: '2026-09-20T00:00:00Z'
---

# Linear Attention 单位下三角矩阵块逆

## 适用计算

用于 chunk 线性注意力中的 `A = (I + L)^(-1)`，其中 `L` 严格下三角。
以下 64 阶矩阵与两个 32 阶叶子来自已有方案，是分块推导实例；其它 chunk 大小须重新确定叶子和块乘规模。

## 块逆与叶子递推

将 `L` 按两个对角块分解，令 `XR=(I+L00)^(-1)`、`XL=(I+L11)^(-1)`：

```text
I + L = [ I+L00     0   ]       A = [ XR                 0  ]
        [  L10    I+L11 ]           [ -XL @ L10 @ XR     XL ]
```

将 `XR` 嵌入左上块得到 `LeafRight`，将 `XL` 嵌入右下块得到 `LeafLeft`，其余位置为零：

```text
Y = I + LeafLeft @ (-L)
A = LeafLeft + Y @ LeafRight
```

每个对角叶子按行求解：

```text
X[i,:] = I[i,:] - sum(L[i,j] * X[j,:], j < i)
```

两个叶子可沿列合并成 `[32,64]` 处理，但各自只对其所属的 32 列归约。
当前行依赖前面已经完成的行，不能把行递推当成独立行并行；单位对角由 `I` 提供。
`-L` 的上三角与 padding 必须为零，否则块乘会引入本不存在的依赖。

## 算子数据链与任务

- Vector 求两个对角叶子；第一层矩阵乘生成 `Y`，第二层消费 `Y`、两个叶子并合成 `A`。
  两层有真实计算依赖，叶子和 `Y` 各自保留到最后一次消费。
- 对角叶子递推和块乘累加保留 FP32；加法初值分别为 `I` 与 `LeafLeft`，不可把后续累加重新初始化。
- 每个 `(sequence, chunk, value-head)` 对应独立矩阵任务；相同 query-key head 的
  `KKT = k' @ k'^T` 可只计算一次，再交给其对应 value-head 任务，可避免重复计算，但不能误配 head；是否复算仍取决于存储和搬运成本。
- 64 阶实例的尾 chunk 用零和单位矩阵中性值补齐；最终仅写有效行。
  两个叶子的打包布局、恢复位置和矩阵块乘的逻辑布局必须一致。

## 数值边界与定位

gate 差值进入指数前的 clip、mask、BF16 舍入与 FP32 累加顺序由该算子的数学契约确定。
已有 GDN intra 变体在生成 `T` 或 `-L` 时进行 gate 的 BF16 舍入，不能把该舍入延后到矩阵乘阶段。

检查点依次为 `KKT`、严格下三角 `-L`、叶子逆、`Y` 和最终 `A`。
叶子及最终结果应满足单位对角、上三角零区；尾块检查只针对有效区及契约要求的 padding。
用这些结构区分叶子递推错误、块布局错误、累加初值错误和中间结果过早复用。
