---
type: Operator
title: 块稀疏注意力反向：选择语义与梯度归约
description: 块稀疏反向的五次矩阵乘、mask/索引与变长语义、query 所有权、共享梯度及数值边界。
tags:
- task.design
- task.optimization
- topic.attention
- topic.precision
status: stable
sources:
- resource: https://gitcode.com/cann/ops-transformer/blob/adc5fd30003da4c73bc478cf42c6f031b491b973/attention/block_sparse_attention_grad/README.md
  role: primary
- resource: https://gitcode.com/cann/ops-transformer/blob/adc5fd30003da4c73bc478cf42c6f031b491b973/attention/block_sparse_attention_grad/op_kernel/block_sparse_attention_grad.cpp
  role: implementation
- resource: https://gitcode.com/cann/ops-transformer/blob/adc5fd30003da4c73bc478cf42c6f031b491b973/attention/block_sparse_attention_grad/op_host/arch35/block_sparse_attention_grad_tiling_arch35.cpp
  role: implementation
- resource: https://gitcode.com/cann/ops-transformer/blob/adc5fd30003da4c73bc478cf42c6f031b491b973/attention/block_sparse_attention_grad/op_kernel/arc35/block_sparse_attention_grad_arch35.h
  role: implementation
- resource: https://gitcode.com/cann/ops-transformer/blob/adc5fd30003da4c73bc478cf42c6f031b491b973/attention/block_sparse_attention_grad/op_kernel/arc35/addr_compute.h
  role: implementation
- resource: https://gitcode.com/cann/ops-transformer/blob/adc5fd30003da4c73bc478cf42c6f031b491b973/attention/block_sparse_attention_grad/op_kernel/arc35/cube_op_bsag_arch35.h
  role: implementation
- resource: https://gitcode.com/cann/ops-transformer/blob/adc5fd30003da4c73bc478cf42c6f031b491b973/attention/block_sparse_attention_grad/op_kernel/arc35/vec_op_bsag_arch35.h
  role: implementation
- resource: https://gitcode.com/cann/ops-transformer/blob/3f54e4334060281fad7b4b682393d22830928a33/attention/block_sparse_attention/README.md
  role: supporting
- resource: https://gitcode.com/jiay0u/bsag-catlass/blob/e3c13c049616745a17d63ff1f5389ae33f449afa/README.md
  role: supporting
- resource: https://gitcode.com/jiay0u/bsag-catlass/blob/e3c13c049616745a17d63ff1f5389ae33f449afa/code/op_kernel/bsag_kernel.cpp
  role: implementation
- resource: https://gitcode.com/jiay0u/bsag-catlass/blob/e3c13c049616745a17d63ff1f5389ae33f449afa/code/op_host/bsag_e2e.cpp
  role: implementation
- resource: https://gitcode.com/jiay0u/bsag-catlass/blob/e3c13c049616745a17d63ff1f5389ae33f449afa/code/test/workload.jsonl
  role: evidence
- resource: https://gitcode.com/jiay0u/bsag-catlass/blob/e3c13c049616745a17d63ff1f5389ae33f449afa/reports/benchmark_final.json
  role: evidence
- resource: https://gitcode.com/jiay0u/bsag-catlass/blob/e3c13c049616745a17d63ff1f5389ae33f449afa/reports/validation_summary.json
  role: evidence
- resource: https://gitcode.com/jiay0u/bsag-catlass/blob/e3c13c049616745a17d63ff1f5389ae33f449afa/reports/bsag_latest_aclnn_comparison.json
  role: evidence
- resource: https://gitcode.com/jiay0u/bsag-catlass/blob/e3c13c049616745a17d63ff1f5389ae33f449afa/docs/performance_report.md
  role: evidence
- resource: https://gitcode.com/jiay0u/bsag-catlass/blob/e3c13c049616745a17d63ff1f5389ae33f449afa/docs/knowledge_hits.md
  role: evidence
created_at: '2026-10-26T00:00:00Z'
updated_at: '2026-11-17T07:28:29Z'
platforms:
- '950'
verified:
- by: bsag-catlass/e3c13c049616745a17d63ff1f5389ae33f449afa
  at: '2026-11-02T07:32:25Z'
---

# 块稀疏注意力反向：选择语义与梯度归约

## 计算语义

本卡针对带块选择信息的注意力反向，区别于 KV 全选的 dense 反向。
`Q/K/V/O/dO/LSE` 中的 `O` 与 `LSE` 必须对应同一次前向、相同 scale 和相同稀疏选择。
来源覆盖 Ascend 950；来源中的具体输入形式分别说明，不拼接成一种通用接口。

```text
D  = rowsum(dO * O)
S  = scale * (Q @ K^T)
P  = exp(S - LSE)
dP = dO @ V^T
dS = P * (dP - D)
dV = P^T @ dO
dQ = scale * (dS @ K)
dK = scale * (dS^T @ Q)
```

五次矩阵乘为 `S、dP、dV、dQ、dK`；`D` 是逐 query 行的点积归约。
`dV` 不乘 scale，`dQ/dK` 各乘一次；稀疏选择以外的位置不能重新进入 P 或梯度累加。

## 两种选择表示与变长边界

| 表示 | 语义与约束 |
|---|---|
| 二值块 mask | 逻辑维度为 `[batch, query-head, query-block, KV-block]`，非零项表示选中物理 KV 块 |
| 物理块索引表 | 来源优化方案为 `[batch, mask-head, max-query-blocks, selected-count]`；mask-head 为 1 或 query-head 数，1 表示共享；负值与越界项忽略，重复项只计算一次，保留首次出现顺序 |

bool mask 转索引必须收集每行非零位置，不能把 0/1 值当块号。稀疏表的轴序属于接口语义。
固定来源的官方说明与源码曾存在 Q/KV block 两轴线性寻址差异；该观测只属于所列版本。
用非对称 mask 核对轴序，全 1 或对称 mask 无法区分两者。

累计终点 `[s0, s0+s1, ...]` 长度为 B；带首零的前缀边界 `[0, s0, s0+s1, ...]` 长度为 B+1。
两者都能表达分段，但起点解码不同，不能直接混用。来源两条路径分别采用这两种表示。
固定来源未覆盖 causal、sink、滑窗和确定性模式，不能由反向公式相同就推定这些模式已支持。

## 稀疏任务与归约

- query 所有权方案以 `(batch, query-head, query-block)` 为任务，任务内遍历该行的有效 KV 块。
  任务数为各 batch 的 `query-heads * ceil(query-length / query-tile)` 之和。
- 变长任务按真实 query 长度展开，但固定容量索引表的行号仍按其声明的最大 query 块数寻址；
  不能把有效任务数量当成选择表的物理行距。
- `Q、dO` 和行标量 D 可在 query 任务内复用；dQ 在本任务内跨所有选中 KV 块累加。
  dK/dV 会收到不同 query 块及共享 KV head 的贡献，需单独组织归约。
- D 可按 query 行现算并保留在片上，或作为前置结果保存；两者的读取与存活期不同。
  FP32 梯度暂存后统一输出是一种数值候选，不能与直接输出的舍入行为视为相同。

## 五矩阵数据链

P 在 S/LSE 就绪后即可计算；dS 需要 P、dP 和 D 全部就绪。
dV 消费 P，dQ/dK 消费 dS；S 完成不能替代 dP 的就绪条件。
流水可让下一 KV 块的 S/dP 与上一块的梯度计算重叠；每份 P/dS 必须带原 query/KV 坐标，
尾部还需消费最后一块的梯度，不能在前向生产结束时提前结束任务。
dS 最后一次消费包含 dQ 和 dK，不能只按其中一条链释放。

来源契约中，空选择的梯度贡献为零；其输出/累加区必须正确清零，重复调用不能残留上次结果。

## 数值特征与区分用例

来源方案中矩阵累加、D、LSE 和 softmax 反向计算使用 FP32，P/dS 在后续矩阵乘前转成输入 dtype。
该舍入位置影响结果，数学等价的重排不能自动视为 bit 等价。
多个任务对 FP32 梯度作原子累加时，加法顺序可能变化，不能承诺确定性；确定性要求需另行设计归约顺序。

能区分本族错误的用例包括非对称块 mask、重复/负值/越界索引、首零与无首零变长边界、
空选择行、多 query 块贡献同一 KV 块，以及多个 query head 共享 KV head。
分别观察 P、D、dS 和三个梯度，可区分选择/坐标错误、scale 错位及归约遗漏。
