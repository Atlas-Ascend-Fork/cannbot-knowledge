---
type: Operator
title: 块稀疏 mask 粒度与计算 Tile 解耦
description: BSA 的 X/Y 块与 Q/KV Tile 分离、压缩索引映射、非连续物理块窗口及索引容量。
tags:
- task.design
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-attention/blockxy-generalization.md
  role: primary
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-attention/golden-and-validation.md
  role: supporting
created_at: '2026-10-23T02:44:15Z'
updated_at: '2026-11-17T07:28:29Z'
platforms:
- a2
- a3
---

# 块稀疏 mask 粒度与计算 Tile 解耦

## 两种尺度

X 决定共享同一 mask 行的 query 范围，Y 决定 mask 每一列覆盖的 KV token 范围。
它们不等于矩阵计算 Tile。来源接口允许 X>0、Y 为128正倍数；被调查的泛化变体只研究
X/Y 都为128倍数的子域，不能把该子域限制提升为全部 BSA 的定义。
以下参数化关系来自静态推导，不能把扩大 X/Y 后的任意形状写成已实测通过。

## Query 分块

同一个 X 区间可切成多个上限 M 行的任务，共享该 mask 行；任务不能跨到另一 mask 行：

```text
q_tiles = ceil(X / M)
valid_rows(i) = min(M, X - i*M)
```

最后一个不完整 X 区间还需按真实 query 长度收缩。扩大 X 不必扩大 M，
同一 mask 行的多个 query 任务可以共享选择表，但各自的 softmax 状态独立。

## 压缩 KV 的逻辑与物理坐标

来源的二值 mask 压缩按物理块号升序生成无重复索引，count 表示有效项数；块号 0 是合法索引，
不能当作结束标记，只消费前 count 项。按该顺序展开为逻辑 KV 流，若选中不完整的物理末块，它一定在最后。
对于有效范围内的逻辑 token 位置 z：

```text
selected_block_position = floor(z / Y)
within_block = z mod Y
physical_token = selected_indices[selected_block_position] * Y + within_block
```

物理末块可能不足 Y，不能将其补齐列计入有效长度。
逻辑窗口需在物理块边界分段读取，每段长度不超过窗口剩余量和当前物理块有效剩余量。
窗口宽小于、等于或大于 Y 都可能出现；即使宽度等于 Y，非对齐起点也可能跨两个物理块。
QK 和 PV 必须使用同一逻辑位置到物理 token 的映射。

## 索引与边界成本

密集容量的索引暂存按 mask 行数、物理 KV 块数及索引字节数计算，包含 batch/head 维度和实际对齐。
同一 mask 行被切成多个 Q Tile 不意味着需要复制其整份索引表，不能无条件再乘 `ceil(X/M)`。
分别检查物理 token/块号与展开后的 mask/选择表线性偏移能否表示；
后者包含 batch、head、query 块和 KV 块的乘积，不能只检查单个块号。

重点区分“物理 mask 列数”与“实际保留块数”。若一个在线窗口可容纳 W 个保留块，
用 W−1/W/W+1 个实际保留块检查窗口切换；还应包含物理列多但保留少、非连续首末块、
KV长度为Y+1且最后块分别选中/未选中的情况。
