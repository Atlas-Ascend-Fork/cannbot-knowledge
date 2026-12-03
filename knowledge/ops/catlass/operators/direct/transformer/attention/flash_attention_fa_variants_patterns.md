---
type: Operator
title: Flash Attention 变体的增量计算知识
description: 分页、变长、sink、量化、两类 FFA、MLA 与 KV 分片的语义和任务变化。
tags:
- task.design
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/flash-attention/fa-variants-patterns.md
  role: primary
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-develop/references/patterns/fa-kernel-handcraft.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-develop/references/patterns/fa-kernel-recipes.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-develop/references/patterns/fa-kernel-compound-features.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-develop/references/patterns/fa-paged-handcraft-recipe.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-develop/references/patterns/fa-sink-handcraft-recipe.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-develop/references/patterns/fa-varlen-handcraft-recipe.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-develop/references/patterns/ffa-handcraft-recipe.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-develop/references/patterns/fa-mla-handcraft-recipe.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-develop/references/patterns/fa-mla-paged.md
  role: supporting
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/flash-attention/flash-attention-infer-patterns.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-design/references/kernels/flash-attention.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-design/references/kernels/flash-attention-npu-reference.md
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

# Flash Attention 变体的增量计算知识

## 使用范围

本卡只记录各变体相对[Dense FA](flash_attention_flash_attention_infer_patterns.md)新增的计算与数据关系。
来源中的不同变体、芯片和模式分别核对；某个 NO_MASK 分页样例通过，不能证明所有 mask 或变长组合已验证。
仅有实现类名而没有数学和输入契约的特化，不据此新增一个算法分支。

## 分页与 mask

Paged KV 将逻辑 token 通过页表映射到物理池；head 映射、mask 和 causal 仍在逻辑坐标上计算。
随机页表、共享 KV 头、页内尾部和物理池边界能区分地址映射错误。
重复页是否表示重复的逻辑 token 由接口定义，不能根据物理地址相同擅自去重。

causal、band、prefix 是不同的可见域。左上对齐 `k<=q` 与右下对齐 `k<=q+Sk-Sq` 不等价；
Sq>Sk 时须允许有符号边界及空有效区。不能对所有非零 mask 类型统一应用 causal 跳块。

## sink

sink 等价于一个 score 为 s、Value 为零的额外列。可初始化 `m=s,l=1,u=0` 后处理普通 KV。
也可在末尾加入：令 `m_new=max(m,s)`，同时更新
`l_new=exp(m-m_new)*l+exp(s-m_new)`、`u_new=exp(m-m_new)*u`。
每个查询行只加一次；KV 分片不能在每个分片重复加入 sink。
按头提供 sink 时，任务分头、合并查询与跨 batch 复用都必须保持正确头坐标。

## 变长

压紧 TND 用存储前缀确定 batch 起点；padded 布局通过有效长度屏蔽存储尾部。
Q 前缀、KV 前缀、任务前缀和 mask 前缀分别推进，不能假设共享同一个偏移。
mask/causal 使用当前 batch 的实际长度，特别是 Q 与 KV 长度不同时。
只有 Q/K/V 数据和布局确实相同时才能共享输入；`Sq=Sk` 不能证明三者相同。

## q8 的比例约定

若量化定义为 `q=round(x*s)`，反量化为 `q/s`；若接口给的是反量化尺度 d，则为 `x≈q*d`。
来源 q8 路径先将 INT8 输入反量化并舍入到 FP16，再执行普通浮点矩阵乘法，
与 SageAttention 的 INT8 QK 路径不同。即使尺度在内积维固定，整数点积后统一缩放在实数代数上等价，
也不能忽略前者逐元素 FP16 舍入带来的数值差异。
必须先明确量化输入语义、尺度粒度及反量化位置，不能笼统写作“乘 scale”。
量化仿真标杆应重现实际舍入和截断；K 平滑与补偿见[SageAttention](flash_attention_fa_sageattention_patterns.md)。

## 正交双 KV 的 FFA

一种来源把两个独立轴上的 K/V 合到同一 score：

```text
S[n,m,k] = scale*(Q[n,m]·K1[n,k] + Q[n,m]·K2[m,k])
P[n,m,:] = softmax(S[n,m,:])
O[n,m]   = Σ_k P[n,m,k]*(V1[n,k]+V2[m,k])
```

两条 QK 和两条 PV 共四组矩阵乘法。两个 score 物理视图可能不同，但相加前必须映射到相同 `(n,m,k)` 逻辑坐标。
两条 PV 消费同一个 P，不能分别归一化。
物化完整 S 会使临时空间随完整 KV 长度增长；流式处理可将中间空间限制在块大小，同时保持两条 score 的对齐和共同状态。

## 共享前缀与私有 KV 的 FFA

另一种来源中的 FFA 使用共享前缀 KV 与各 batch 私有 KV。数学上先连接两段逻辑 KV，再做一次全局 softmax。
可用页表表达拼接而无需复制 KV，但不能把两段分别 softmax 后相加。
PSE、RoPE、sink 与量化若同时出现，需要由当前接口明确各自作用位置和顺序。
此变体与上一节的正交双 KV 不是同一种计算，不应只凭 FFA 缩写复用方案。

## MLA 的 latent 与位置分量

一种 MLA 形态的分数与 Value 为：

```text
S = scale*(Qc@Cᵀ + Qr@Krᵀ)
V = C
O = softmax(S)@C
```

压缩 latent C 同时参与打分和输出，位置分量 Kr 只参与打分，不能把它们合并成独立 V 的普通 Attention 输入。
可比较 Q 头打包、latent 复用和 KV 分片；分片需要额外结果槽位与归并，并按实际长度平衡负载。
来源的 latent/位置维度 512/64、若干固定头数是其配置范围，不是该公式的固有限制。
这里没有外部稀疏选择语义；带窗口/压缩索引及独立 metadata 的场景另见 SparseFlashMLA 家族。

## KV 分片的稳定合并

对每个非空分片，保存最大值 `m_j`、分母 `l_j`，令 `m*=max_j(m_j)`：

- 若输出未归一化 `u_j`，则 `u=Σexp(m_j-m*)*u_j`、`l=Σexp(m_j-m*)*l_j`，最后 `O=u/l`。
- 若输出已归一化 `O_j`，合并权重必须为 `w_j=exp(m_j-m*)*l_j`，最后 `O=Σw_j*O_j/Σw_j`。

两种分片结果不能混用同一公式；最大值取 max，不是累加。
空分片跳过，全屏蔽行按接口约定处理；sink 依前述规则只加入一次。
分片并行度收益必须覆盖局部结果写回与合并成本，概率转换或累加次序变化也须纳入精度验证。
