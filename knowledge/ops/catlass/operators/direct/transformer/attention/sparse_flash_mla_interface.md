---
type: Operator
title: SparseFlashMLA 张量与长度契约
description: 原始和压缩 KV、有效长度、分页、sink 与输出的逻辑契约及来源覆盖边界。
tags:
- task.design
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-flash-mla/interface.md
  role: primary
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-flash-mla/workflow.md
  role: supporting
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

# SparseFlashMLA 张量与长度契约

## 输入与输出关系

| 数据 | 逻辑含义 |
| --- | --- |
| Q | 查询，按 batch、查询头、查询位置和 D 解释 |
| 原始 KV / 压缩 KV | 两组独立存储；每组内部 K 与 V 共享 |
| 两组稀疏索引 | 各自的容量、扫描规则与物理选择 |
| 两组页表 | 各自的页大小、物理页映射和有效长度 |
| `cu_seqlens` | 长度 B+1 的存储前缀，决定各 batch 在压紧张量中的起点 |
| `seqused` | 长度 B 的有效长度，不等同于存储前缀差 |
| sink | 按查询头区分的额外零 Value score |
| scale / ratio / mask / window | 打分缩放、压缩比例与可见范围 |
| metadata | 调度描述，不改变数学选择或张量内容 |

`cmp_residual` 描述原始长度相对压缩比例的余数，不是 TopK 尾块长度。
原始与压缩分支的 K 容量、页大小、页表与长度不能共用一套值代替。
GQA 中 `G=Nq/Nkv`，查询头 h 对应 KV 头 `floor(h/G)`。

来源中的最小逻辑布局如下；两组 KV/索引各用自己的长度和容量：

| 张量 | 布局与类型 |
| --- | --- |
| Q | BSND `[B,Sq,Nq,D]`；TND `[Tq,Nq,D]` |
| 每组 KV | BSND `[B,Sk,Nkv,D]`；TND `[Tk,Nkv,D]`；分页 `[page_count,page_size,Nkv,D]` |
| 每组索引 | INT32；BSND `[B,Sq,Nkv,K]`；TND `[Tq,Nkv,K]`，按 KV 头存储 |
| 每组页表 | INT32 `[B,max_pages_per_batch]` |
| cu / used | INT32 `[B+1]` / `[B]`；cu 首项为 0、非递减，used 非负且不超过对应存储容量 |

## 存储布局与有效域

TND 的 Q 与 KV 分别按自己的存储前缀定位；有效长度用于裁剪计算域，不能代替存储起点。
分页中，逻辑位置 j 先查 `page_table[b,floor(j/page_size)]`，再加页内位置 `j mod page_size` 和实际张量步长。
重复物理页与跨 batch 共享页可以合法存在；数学上的逻辑位置和重复贡献不能因此消失。
普通 SWA 消费原始 KV，必须核对其原始页表；不参与计算的压缩辅助页表不检查页号映射，
但仍须满足该入口声明的 rank、dtype 和 shape 契约。

来源标杆和 metadata 优先使用有效长度，某主算子版本使用存储前缀差。
两者存在差异时必须明确采用的契约，不能仅凭形状相同判定匹配。

## 来源中的输出约定

设备输出 O 与 Q 形状、类型相同；LSE 在 BSND 路径为 `[B,Nkv,Sq,G]`，在 TND 路径为 `[Nkv,Tq,G]`，
关闭时为长度 0 的张量。来源 CPU 标杆的 TND O 使用 FP32、LSE 为 `[Tq,Nkv,G]`，关闭时为 None。
比较时需要显式对齐布局、类型和关闭状态，元素总数相同不能证明布局一致。
无效行的零写入与有效行数学含义见[计算契约](sparse_flash_mla_computation.md)。

## 历史覆盖范围

以下是来源 Arch22 版本的覆盖范围，不是该数学家族的永久上限，也不是当前新增验证结果：

- FP16/BF16，D=512，Nkv=1，Nq 属于 `{1,2,4,8,16,32,64,128}`。
- SWA 的 ratio=1；CFA/HCA 为 128；CSA 为 4。CSA 的 K 支持 1～8192，不要求为 512 的倍数。
- SWA 原始 mask=4、左右窗口为 127/0；虽然压缩分支不参与计算，旧入口仍要求压缩 mask=3。
- 布局组合为 BSND/BSND、TND/TND、BSND/PA、TND/PA；页大小为 16 的倍数，范围 16～1024。
- sink 是非空 FP32 `[Nq]`。字段名包含 optional 不证明来源实现支持省略。
- 来源入口拒绝非空 `topk_length`，None/空张量表示未启用；SWA 中合法的压缩辅助输入不应仅因其存在而改变计算模式。
- scale 为有限 double，包含 0、负数及超出 FP32 有限范围的值；数值处理边界见计算卡。
- 主算子要求 B>0，TND 总 Q 存储量>0；独立 metadata 的 B=0 行为另行定义，不能套用主算子限制。

其它模式、类型、长度组合应由当前接口明确；不能根据辅助函数或局部实现片段扩张支持声明。
