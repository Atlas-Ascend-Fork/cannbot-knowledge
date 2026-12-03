---
type: Operator
title: 块稀疏注意力任务与在线流水
description: BSA 的 query 所有权、压缩 KV 流、S/P/局部输出生命周期、行状态代际及任务分批。
tags:
- task.design
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-attention/scheduling-and-pipeline.md
  role: primary
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-attention/catlass-components.md
  role: supporting
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-attention/task-boundary-sync-patterns.md
  role: supporting
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-attention/host-workspace-and-batching-patterns.md
  role: supporting
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-attention/throughput-structure-rules.md
  role: supporting
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-attention/device-pipeline-and-reduce-facts.md
  role: supporting
created_at: '2026-10-23T02:44:15Z'
updated_at: '2026-11-17T07:28:29Z'
platforms:
- a2
- a3
---

# 块稀疏注意力任务与在线流水

## Query 所有权方案

一个候选方案由一个任务拥有一个 query 行块，遍历该 mask 行选择的全部 KV，任务内完成输出归一化。
不做 KV split 时，每个 head 对长度 Sq 的任务数为：

```text
floor(Sq/X)*ceil(X/M) + ceil((Sq mod X)/M)
```

M 是 query Tile 行数上限。不同任务即使行数相同，实际保留 KV token 数也可能不同。
同一 mask 行的多个 query Tile 可分组复用 K/V；GQA 共享 KV head 不意味着其 mask 相同。
Q 在整个任务的多个 KV 窗口间复用，QK 与 PV 对同一窗口采用完全一致的稀疏映射。

## 算子数据链

```text
选择表 → 按保留块装载 K/V
QK → S → online softmax → P → PV → 局部输出 → rescale/最终归一化
```

| 数据 | 生产与最后消费 |
|---|---|
| 选择索引/count | mask 压缩产生，QK/PV 对同一任务共享；任务切换不能提前改变在途任务的映射 |
| Q | 当前 query 任务读取，全部 KV 窗口的 QK 消费完才能装载下一任务覆盖同一区域 |
| S | QK 产生，所属窗口的 softmax 最后读取后可复用 |
| P | softmax 产生，所属窗口的 PV 最后读取后可复用 |
| 局部输出 | PV 产生，所属窗口的 rescale 最后读取后可复用 |
| m/l/alpha/Oacc | 属于具体 query 行与在线窗口代际；最终 O/LSE 需要最后一次更新后的状态 |

S、P 和局部输出的单份空间分别为 `M*N*sizeof(score)`、`M*N*sizeof(P)`、`M*D*sizeof(acc)`，
其中 N 为对应在线组的存储列容量，按各区域布局和对齐计算，再乘真实在途份数。
QK 的计算块、PV 累加块与 online softmax 的组宽可以不同，
但逻辑 KV 顺序、有效列和状态更新必须对应，不能用同一个宽度常量隐式代替全部粒度。

## 跨窗口与跨任务的特殊依赖

- 多个 Vector 参与方分行生产 P 时，PV 必须等到其所需的全部有效行完成。
  若所选协议要求全部参与方完成通知，分到零行的一侧也须履行该控制协议，不能直接退出导致永久等待。
- P 已就绪只表示 PV 的输入可用，不表示 m/l 更新、局部输出 rescale 或整个槽生命周期已结束。
- 延迟消费多个窗口时，alpha、shape、首末标志和任务坐标须保留到对应消费者完成，不能被后续窗口覆盖。
- 第一窗口初始化本任务 m/l，不能读上一任务状态；最后归一化需等待所有窗口的 O 更新。
- LSE 若复用 l 的空间，必须在 O 最后一次使用 l 之后；LSE 异步搬出仍读取的 scratch
  也不能被下一任务的 softmax 覆写。

历史三槽、延迟两步是上述关系的一种具体安排，不要求所有方案采用相同槽数或通知编号。
只把任务分给多个核不等于跨任务流水；下一任务的 Q/K/V 预取需与上一任务最后消费协调。

## 分批驻留

暂存随总窗口数增长时，可将完整 query 任务分批执行，复用批内 S/P/局部输出空间。
该方案要求任务在批内完成；若把一个任务拆到多批，必须另行保存它的 m/l/Oacc 和稀疏游标。
区分全局任务号、query 行与选择索引，以及批内槽号，不能用批内重编号覆盖仍有全局含义的行状态。
