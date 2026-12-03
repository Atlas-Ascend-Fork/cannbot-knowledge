---
type: Operator
title: 块稀疏注意力工作量与结构候选
description: 以实际保留 token 建模 BSA 工作量，比较 mask 压缩、query 分组复用和在线窗口组织。
tags:
- task.design
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-attention/performance-hypotheses.md
  role: primary
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-attention/execution-and-measurement.md
  role: supporting
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-attention/throughput-structure-rules.md
  role: supporting
created_at: '2026-10-23T02:44:15Z'
updated_at: '2026-11-17T07:28:29Z'
platforms:
- a2
- a3
---

# 块稀疏注意力工作量与结构候选

## 稀疏工作量

K/V 的 head dimension 同为 D 时，QK+PV 的有效工作量近似为：

```text
FLOPs = 4 * sum(M_t * R_t * D, over query tasks t)
```

M_t 是任务有效 query 行数，R_t 是它实际保留的 KV token 数。
mask 扫描成本仍受物理 mask 大小影响；计算 Tile 的 padding 也不会因稀疏压缩自动消失。
任务数相同不代表工作量相同，按保留 token 数观察负载偏斜。

## BSA 特有候选与前提

| 候选 | 必须同时考虑的算子条件 |
|---|---|
| 先压缩选择索引，再连续推进有效 KV | 保留物理末块有效长度；不为未选块执行有效计算，不把 Tile padding 当成有用 FLOPs |
| 同一 X mask 行的多个 Q Tile 分组 | 可共享选择表和 K/V；每个 Q Tile 的 m/l/U 独立，GQA 下先核对 mask 是否相同 |
| 扩大 online 窗口或 PV 累加范围 | 可减少归约或交接，但增加同时存活的 S/P/状态；online 扩窗可能改变归约与状态更新，PV 扩宽可能改变矩阵累加顺序，分别核对 P 转换与舍入路径 |
| 延迟 PV 与后续 softmax 重叠 | 保存窗口代际的 alpha 和坐标；少窗口、最后窗口仍需完成对应消费 |
| 提前发布 P 就绪 | P 的全部有效行已完成，后续更新只触及 PV 不读取的行状态；不能提前释放整槽 |
| 融合 mask 预处理 | 所有计算消费者开始前，索引/count 已完整可见；无任务参与方不能破坏所需协作边界 |

均匀 batch 长度时，一些前缀表可由公式直接得到：

```text
q_prefix(b) = b * Sq
kv_prefix(b) = b * Sk
tasks_per_head = floor(Sq/X)*ceil(X/M) + ceil((Sq mod X)/M)
task_prefix(b) = b * Nq * tasks_per_head
```

变长 batch 不可套用这些乘法前缀。
本算子必要的 mask 压缩、metadata、主计算及 O/LSE 后处理均属于完整调用；
计时和瓶颈判定使用[通用瓶颈知识](../../../../../shared/guides/performance_bottleneck_analysis.md)，不从历史固定性能比率预测收益。
