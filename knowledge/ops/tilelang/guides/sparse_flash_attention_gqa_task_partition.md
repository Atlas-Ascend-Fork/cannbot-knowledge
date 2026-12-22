---
type: Guide
title: 稀疏 Flash Attention GQA 的任务切分
description: 说明 SFA 按 query 位置、KV head 和组内 Q heads 分片的任务映射，以及共享稀疏索引、核内 topk 遍历与 Cube/Vector
  分工。
tags:
- task.design
- task.implementation
- topic.tiling
- topic.data_movement
status: stable
sources:
- resource: https://github.com/tile-ai/tilelang-ascend/blob/24d0bc21f1ca896616a6b6dcf12e421a8e005c24/examples/sparse_flash_attention/example_sparse_flash_attn_gqa.py
  role: primary
- resource: https://github.com/tile-ai/tilelang-ascend/blob/24d0bc21f1ca896616a6b6dcf12e421a8e005c24/README.md
created_at: '2026-11-28T08:04:54Z'
updated_at: '2026-12-07T07:18:02Z'
platforms:
- a2
- a3
aliases:
- sfa
- sparse_attention_fwd
- sparse_flash_attn_gqa
---

# 稀疏 Flash Attention GQA 的任务切分

## 任务切分

任务按 batch、query 位置、KV head 及组内 Q head 分片划分，每个任务负责其分片的完整输出。不同任务之间没有依赖，可以分核并行；一个任务内顺序遍历所有稀疏索引块，更新 online softmax 的最大值、指数和与输出累加值。

Q 的布局为 `[B, Sq, Hq, D]`，KV 为 `[B, Skv, Hkv, D]`，稀疏索引为 `[B, Sq, Hkv, topk]`。设 `g = Hq // Hkv`，同一 query 下的 g 个 Q heads 共享一个 KV head，也共享一份稀疏索引。与沿 q_seq 组织多行 Q 的 GQA 切分不同，sparse FA 中不同 query 的稀疏 KV 索引可能不同，而同一 query 的组内 Q heads 共享索引，因此将组内 heads 放到矩阵行维度能复用同一份 gather 后的 KV；沿 q_seq 切分则需要处理各行不同的 KV。

下方骨架先说明固定源码中 `REPLICATE_H=1`、不再拆分组内 Q heads 的路径。源码测试采用 `B=2、Sq=273、Hq=64、Hkv=4`，共 `2184` 个逻辑任务，每个任务负责 `16` 个 Q heads。

未对组内 Q heads 进一步分片时，任务数为 `B × Sq × Hkv`，映射骨架如下：

```python
g = heads_q // heads_kv
all_tasks = batch * seq_len * heads_kv

with T.Kernel(all_tasks, is_npu=True) as (cid, vid):
    s = cid % seq_len
    b = (cid // seq_len) % batch
    hkv = cid // (seq_len * batch)
    h_begin = hkv * g
    h_end = h_begin + g
    # 本任务处理 Q[b, s, h_begin:h_end, :]
    # 沿 Indices[b, s, hkv, :] gather KV，写出对应 Output 行
```

固定示例覆盖每组 16 个 Q heads。推广到 `g > 64` 且 `g` 为 64 的整数倍时，可按 64 个 Q heads 划分任务，每个分片独立 gather、累加并写回，任务数为 `B × Sq × Hkv × (g / 64)`。实现时需按分片宽度统一 QK/PV、工作区和写回切片，并显式处理两个 Vector 子块分工中的奇数尾行。

一个 Cube 与两个 Vector 子块协作处理一个任务。两个 Vector 在 gather 时各负责一半索引，在 softmax 和输出累加时各负责一半 Q head 行。Q 留在 L1 供各轮 QK 复用；输出累加值留在 UB，直到最后一个稀疏索引块处理完才归一化并写出。

## 五个阶段

以下流程对应固定源码的因果路径：`topk` 必须是每轮索引块长度 `Ktile` 的整数倍；输入索引须有效且已按因果范围筛选，源码不处理索引尾块。使用其他索引块长度时，还需核对两 Vector 子块的索引分工和搬运边界。

设每个任务处理 `Htile` 个 Q heads：未切分时 `Htile=g`；推广设计按 64 个切分时，`Htile=64`。每个稀疏索引块依次经过五个阶段：

| 阶段 | 执行侧 | 工作 |
|---|---|---|
| V0 | Vector | 读取索引，按索引 gather KV，将 `[Ktile, D]` 数据写到 GM 工作区 |
| C1 | Cube | 计算 `[Htile, D] × [D, Ktile]` 的 QK，将 score 写到 GM 工作区 |
| V1 | Vector | 更新最大值、指数和与旧输出重缩放，写出 FP16 概率块 |
| C2 | Cube | 计算 `[Htile, Ktile] × [Ktile, D]` 的 PV，将本轮输出贡献写到 GM 工作区 |
| V2 | Vector | 将本轮贡献合入输出累加值，最后一轮后归一化并写出 |

同一块遵守 `V0 → C1 → V1 → C2 → V2`。online softmax 的状态跨稀疏索引块保留，不能直接把各块归一化后的输出相加；沿 topk 分核时需要额外设计部分 softmax 状态的合并。

这里采用单 `KV` 张量布局，QK 和 PV 使用同一个 `kv_l1` 缓冲，因此一次 gather 的结果可供当前块的两阶段复用。对于 K、V 独立存储的稀疏注意力，仍需分别取得 K 和 V，不能直接套用这一复用结论。
