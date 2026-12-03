---
type: Operator
title: 块稀疏注意力的选择、布局与精度语义
description: 非量化 BSA 的块 mask、GQA head 映射、TND/BNSD 长度、两种精度路径及 O/LSE 边界。
tags:
- task.design
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-attention/semantics-and-dispatch.md
  role: primary
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-attention/scope-and-evidence.md
  role: supporting
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-attention/golden-and-validation.md
  role: supporting
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-attention/blockxy-generalization.md
  role: supporting
created_at: '2026-10-23T02:44:15Z'
updated_at: '2026-11-17T07:28:29Z'
platforms:
- a2
- a3
---

# 块稀疏注意力的选择、布局与精度语义

## 保留集合与输出

对 batch b、query head h、query token s，mask 行号为 `floor(s/X)`，
KV head 为 `floor(h/(Nq/Nkv))`。mask 的 1 保留一个长度 Y 的物理 KV 区间，末块只贡献有效 token。
同一 KV head 对应的 query heads 可以有不同 mask。scale 为显式输入，不强制等于 `1/sqrt(D)`。
在来源所述可选 mask 接口中，省略 mask 表示保留全部有效 KV；不是所有 BSA 接口都允许省略。

对非空保留集合 J：

```text
score_j = scale * dot(q, k_j)
m = max(score_j, j in J)
l = sum(exp(score_j-m), j in J)
O = sum(exp(score_j-m)*v_j, j in J) / l
LSE = m + log(l)
```

O 与 Q 的布局和 dtype 一致；可选 LSE 为 FP32，形状对应 Q 的 D 轴替换为 1。
空稀疏行的 O/LSE 需要单独定义，不能从“跳过计算”推导为零或负无穷。

## 当前知识覆盖的输入域

来源为 A2/A3 非量化 BSA，X>0，Y 是128正倍数，X 不要求128对齐。
稀疏块大小与计算 Tile 是两种尺度，详见[块划分](sparse_attention_blockxy_generalization.md)。

| 项目 | 语义 |
|---|---|
| 数据与 heads | Q/K/V 同为 FP16 或 BF16，D 为64或128；Nkv>0，Nq 为 Nkv 整数倍 |
| TND | Q 为 `[ΣSq,Nq,D]`，K/V 为 `[ΣSk,Nkv,D]`；两份长度列表必传、等长，分别求和等于 Q/KV 的 T；逐 batch 给长度，不是累计终点 |
| BNSD | Q 为 `[B,Nq,Sq_max,D]`，K/V 为 `[B,Nkv,Sk_max,D]`；有效长度列表成对提供且各含 B 项，每项不超过对应物理 S；省略表示物理满长 |
| 块 mask | `[B,Nq,ceil(Sq_max/X),ceil(Sk_max/Y)]`，值为0/1；TND 的 max 来自长度列表，BNSD 来自物理形状 |
| 无效区 | 各 batch 有效 Q/KV 以外的稀疏位置为零；输出 padding 行为需另行约定 |

BNSD 有效长度只限制计算范围，不能缩小物理 stride。以下地址按元素计：

```text
TND q(b,s,h)   = ((sum(Sq[:b])+s)*Nq+h)*D
BNSD q(b,s,h) = ((b*Nq+h)*Sq_max+s)*D
```

K/V 使用其 Sk、Nkv 和物理 stride。TND LSE 的 token stride 为 Nq，BNSD LSE 的 head stride 为 Sq_max。
K 在 QK 中是转置逻辑视图，不要求物理转置整个 K。

## 两种数值路径

| 中间量 | innerPrecise=0 | innerPrecise=1，仅 FP16 |
|---|---|---|
| 矩阵累加 | FP32 | FP32 |
| QK score 写出 | FP32 | FP16 |
| scale/max/exp/sum 与 rescale 状态 | FP32 | FP16 路径，按参考表达式的实际 dtype |
| 供 PV 使用的 P | 转为输入 dtype | FP16 |
| PV 交接与 O 更新 | FP32 | FP16 |
| 最终 O | 输入 dtype | FP16 |
| LSE | FP32 log/add | FP16 log/add 后转 FP32 |

来源覆盖两种 layout ×（FP16模式0、FP16模式1、BF16模式0）× LSE开关，共十二种组合。
这是已知输入域，不要求新任务无条件支持全部组合，也不证明量化、paged、BSND、dense mask、
BF16模式1或其它精度模式已支持。

## 能区分语义错误的边界

非连续块、不同 query head 的不同 mask、GQA、X 非对齐及 X>128、Y 跨多个计算块、
KV 物理末块、BNSD padding 和 TND 多 batch 能区分选择与寻址错误。
空行、非正长度、非二值 mask、无效 KV 块置1及非有限输入不从历史正常用例外推行为。
补零 K/V 不能替代尾列屏蔽，否则 score=0 仍会增加 softmax 分母。
