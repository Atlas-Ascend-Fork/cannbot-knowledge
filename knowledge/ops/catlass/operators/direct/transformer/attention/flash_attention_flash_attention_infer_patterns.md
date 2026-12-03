---
type: Operator
title: Flash Attention 前向计算与数据流
description: Dense Attention 的在线 softmax、mask、GQA 复用、跨块状态与精度边界。
tags:
- task.design
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/flash-attention/flash-attention-infer-patterns.md
  role: primary
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-design/references/kernels/flash-attention.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-design/references/kernels/flash-attention-npu-reference.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-develop/references/patterns/fa-kernel-handcraft.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-develop/references/patterns/fa-kernel-recipes.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-develop/references/patterns/fa-kernel-compound-features.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-develop/references/patterns/flash-attention.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-develop/references/patterns/a2-a3-flash-attention-stage-design.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-develop/references/patterns/fa-handcraft-pitfalls.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-develop/references/shape-constraints.md
  role: supporting
created_at: '2026-10-22T00:00:00Z'
updated_at: '2026-11-17T07:28:29Z'
platforms:
- a2
- a3
verified:
- by: process:fa-source-cross-check
  at: '2026-10-22T00:00:00Z'
---

# Flash Attention 前向计算与数据流

## 计算与家族边界

Dense Attention 前向为 `O=softmax(scale*QKᵀ+mask)*V`。MHA/GQA/MQA 的区别在于查询头与 KV 头映射：
`G=Nq/Nkv`，查询头 h 使用 KV 头 `floor(h/G)`。
带二值块稀疏选择的前向、梯度计算和具有压缩/索引语义的 SparseFlashMLA 分别使用对应家族知识，不能从 FA 推定其契约。
布局、dtype、D 对齐、mask 类型和长度表达是具体接口的条件，不是 FA 数学定义本身。

本卡保留来源中可独立于实现语言使用的算法知识。来源版本的 A2/A3 覆盖不能推定为所有芯片上的实现验证。
分页、变长、sink、q8、两类 FFA 与 MLA 的增量知识见[变体卡](flash_attention_fa_variants_patterns.md)；
K 平滑和 INT8 QK 的量化算法见[SageAttention](flash_attention_fa_sageattention_patterns.md)。

## 在线 softmax

每个查询行维护最大值 m、分母 l 和未归一化输出 u。对一个含有效 KV 的 score 块 S：

```text
m_new = max(m, max(S))
alpha = exp(m-m_new)
E     = exp(S-m_new)
l_new = alpha*l + sum(E)
u_new = alpha*u + E@V
O     = u/l                         # 全部 KV 块完成后
LSE   = m+log(l)                    # 接口要求时
```

无效 score 不参加 max、sum 和 PV。没有先验贡献时，初态为 `m=-∞,l=0,u=0`，
首个有效块按 `alpha=0` 处理，避免 `-∞-(-∞)`。若 sink 已播种状态，则保留其贡献，不能强制首块 alpha=0。
完全无有效 KV 的查询行单独按接口约定输出，不能直接执行 `u/l`。
跨块最大值变化时，l 与 u 必须使用同一 alpha；只重标度分母或只重标度输出都会改变结果。
若对 u 原地重标度，不能与向同一 u 累加 PV 并发；即使 PV 采用原子累加，也不能与普通重标度写并发。

## mask 与逻辑坐标

布尔 mask 表示保留或排除，具体 0/1 含义由接口给出；加性 mask 是加入 score 的值，不能混为索引选择。
非方形序列的 `k<=q` 与右下对齐的 `k<=q+Sk-Sq` 是不同因果契约。
仅当一个 KV 块对当前任务所有查询行均不可见时，才可跳过整块。
部分可见块必须逐行处理有效域；将 K/V 尾部补零仍会产生有限 score，不能保证 padding 的 softmax 概率为零。
所有 mask 和因果判断使用逻辑 token 坐标，不能用分页后的物理位置代替。

## 任务映射与 KV 复用

查询任务可持有一个 Q 块，按 KV 块顺序更新 m/l/u，最后写出该查询块。
GQA 中共享 KV 的多个 Q 头可打包到矩阵 M 维，提高同一 K/V 的复用；展开行必须能还原查询位置与查询头。
Sq 小或查询任务数少时可能并行度不足，可比较头切分与 KV 分片，但二者会分别引入重复 KV 读取或归并成本。
不能只根据更大的矩阵块推定更高的端到端性能。

| 中间数据 | 算子中的依赖与复用边界 |
| --- | --- |
| Q | 当前查询任务的全部 QK 消费完成 |
| K/V | 本 KV 块的 QK/PV 消费分别完成 |
| S | 当前块最大值、指数及分母计算完成 |
| P/E | 对应 PV 的全部输出列块完成 |
| 块输出 | 已合入对应查询任务的 u |
| alpha、m/l/u | 同一查询任务、同一 KV 迭代；最终归一化或下次更新完成 |

分开计算行与搬运行的方案，需要同时满足 KV 数据就绪与全部 P 行就绪，不能只等待局部行分区。
具体存储层级和传输能力由目标芯片设计规则决定；这里不规定某一语言的流水组件或固定缓冲份数。

## 精度边界与定位

m/l/u 使用 FP32 是来源中的数值策略；PV 前将 E 转成低精度会改变乘法输入，
其转换位置、分母是否仍用转换前的 E，以及最终输出类型应在当前方案中明确。
数学等价的归一化、分片和累加次序不能自动视为逐 bit 相同。

只有多 KV 块失败时，重点核对 alpha 的方向、m/l/u 是否串任务、块输出是否过早复用以及最后一块是否完成累加。
只有 GQA 失败时，核对头映射和打包行的还原；只有尾块或非方形因果失败时，核对有效域与逻辑坐标。
有区分力的用例包括多个 GQA 比例、多 KV 块、非整块长度、不同 Q/KV 长度、部分可见块和全屏蔽行。
具体容差及验收过程采用工作流已经冻结的精度策略，不能从历史 FA 示例带入一组固定阈值。
