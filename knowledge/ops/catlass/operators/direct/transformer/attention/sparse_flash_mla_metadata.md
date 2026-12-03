---
type: Operator
title: SparseFlashMLA 调度 metadata
description: 有效长度与任务分区、空 batch、分片槽位及历史 metadata 兼容格式。
tags:
- task.design
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-flash-mla/metadata.md
  role: primary
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-flash-mla/development.md
  role: supporting
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-flash-mla/validation.md
  role: supporting
created_at: '2026-10-23T02:44:15Z'
updated_at: '2026-11-17T07:28:29Z'
platforms:
- a2
- a3
---

# SparseFlashMLA 调度 metadata

## 调度依赖

metadata 依赖 batch、头数、D、长度值、索引容量、布局、模式、窗口和压缩比例。
来源公开 metadata 接口不接收 Q/KV 数值、主输入 dtype、scale、sink、实际页映射或张量步长，
不能要求生产端据这些缺失信息生成或校验字段；与调度无关的数据由主算子读取本次真实输入。
如果不读取实际稀疏索引，基于 K 和可见长度只能估计成本，不能声称已经得到实际选中数量。

长度数组的值改变，即使形状不变，也可能使调度失效。只改变页表内容且不改变任务划分时，主算子仍须读取本次页表。
Q/头任务采用半开区间完整分区，每个合法任务恰好归属一个区间。
可按 `有效 M * ceil(估计选中量/处理宽度)` 加访存成本估算负载，再对成本前缀分区；平均分 batch 并不保证负载均衡。
表的容量与实际使用核数分别记录。

## 空 batch 与零计算任务

- `cu_q[b+1]=cu_q[b]` 表示没有输出存储，跳过该 batch，不占用逻辑任务和输出槽位。连续空 batch 必须连续跳过。
- 有输出存储但有效 Q 或 KV 长度为零时，仍可能需要写零 O/LSE；必须有零计算任务或等价的完整清零安排。
- 跳过无存储 batch 与执行零计算任务的计数规则不同，不能统一用一个空 batch 分支处理。

例如 H=64、每任务处理两个 Q 位置，`cu_q=[0,2,2,5]`：任务分别覆盖 batch 0 的两行、
batch 2 的前两行和最后一行，对应 128、128、64 个展开行，共三个任务；不能插入零行的伪任务。
调度游标应从上次位置继续推进，不能每个任务都从 batch 0 重扫。

## KV 分片与输出槽位

仅在查询任务不足且 KV 足够长时考虑 KV 分片；128 窗口 SWA 不应默认分片。
metadata 必须同时给出分片数量、局部结果槽位、归并覆盖范围，且所有部分与同一查询任务对应。
主计算没有归并能力时不能生成需要归并的任务。
合并公式与概率舍入差异见[计算契约](sparse_flash_mla_computation.md#分片合并)。
不同合法分区的 metadata 可以产生相同算子结果，不要求表内容逐字相同。

## 历史外部兼容格式

以下只用于兼容来源的调度表；新主算子与 metadata 成对设计时可以使用明确版本的新格式。

来源表为 INT32[1024]，含 36 条主计算记录（每条 9 个元素）、72 条归并记录（每条 8 个元素），
共 900 个已用元素，余 124 个保留。两类记录起点分别为 `9*i`、`324+8*v`。

| 记录 | 内容 |
| --- | --- |
| 主计算 | 使能；起点 `(BN2,Mblock,S2block)`；终点三元组；首个归并 workspace 索引；最大 S2 循环数 |
| 归并 | 使能；BN2；Mblock；workspace 索引；分片数；M 起点；M 数量；保留位 |

其中 `BN2=b*Nkv+kv_head`，任务边界按三元组字典序构成半开区间；末尾可表示为 `(B*Nkv,0,0)`。
相邻参与核的区间满足前一终点等于后一起点；未工作核关闭，保留区清零。
仅主计算、不分片时，起止 S2block 与首个归并 workspace 索引均为 0，归并记录区全零。
块坐标不是 token 偏移。来源 CSA 的 M 块基数为 G，SWA/HCA 为 256，S2 块基数为 512；这些是该格式的解释条件。
不要从保留区容量反推出 batch 必须不超过某个数；逐 batch 数据若另有存储，应按实际格式计算。
