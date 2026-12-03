---
type: Operator
title: SparseFlashMLA 选择集合与数值计算
description: 共享 KV 的窗口、压缩与索引选择，sink、概率舍入及分片合并的计算契约。
tags:
- task.design
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-flash-mla/computation.md
  role: primary
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-flash-mla/validation.md
  role: supporting
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-flash-mla/interface.md
  role: supporting
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-flash-mla/development.md
  role: supporting
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-flash-mla/pipeline.md
  role: supporting
created_at: '2026-10-23T02:44:15Z'
updated_at: '2026-11-17T07:28:29Z'
platforms:
- a2
- a3
---

# SparseFlashMLA 选择集合与数值计算

## 计算边界

本卡描述支持原始和/或压缩 KV 选择、每组内部 K 与 V 共享数据的 SparseFlashMLA，不包含独立 RoPE、压缩 KV 生成或 TopK 排序。
SWA 使用原始窗口；CFA/HCA 使用窗口与可见压缩前缀；SCFA/CSA 使用窗口与压缩索引选择。
这些模式名称须结合接口中的选择规则判断，不能只按名称套用。

令 `J=A⧺B` 为原始选择与压缩选择连接成的有序列表。索引重复出现时，其多次贡献均保留，不能先去重或直接转换成布尔 mask。
对一个 Q 行、一个头：

```text
z_j = scale · dot(q, kv_j)
Z   = exp(sink_h) + Σ(j∈J) exp(z_j)
O   = Σ(j∈J) exp(z_j) · kv_j / Z
LSE = log(Z)
```

sink 是额外的零 Value 项，不乘 attention scale，每个输出行只计一次；省略 sink 与 `sink=0` 不等价。

## 可见范围与索引扫描

设原始有效长度为 `Lo`、Q 有效长度为 `Lq`、压缩有效长度为 `Lc`，当前 Q 行为 `t`，其右对齐坐标为 `p=Lo-Lq+t`。
以下区间均为半开区间，并裁剪到有效存储范围：

| 原始选择模式 | 逻辑 KV 范围 |
| --- | --- |
| mask 4 | `[max(0,p-wL), p+1+wR)`；`wL=-1` 表示从 0 开始 |
| mask 3 | `[0,p+1+wR)` |
| mask 0 | `[0,Lo)` |

因果压缩可见长度为 `C=min(Lc,floor((Lo-Lq+t+1)/ratio))`；非因果为 `min(Lc,floor(Lo/ratio))`。非正长度表示空集合。
压缩索引容量 `K`、本行扫描槽数、实际选中数量和物理 KV 地址是四个不同的量。
`sparse_block_size=1` 时最多扫描前 `min(K,C)` 个槽；一般情形为 `min(K,ceil(C/sparse_block_size))`。
行存储步长仍由容量 K 决定，不能随可见长度缩短。

来源索引契约中，`-1` 结束本行扫描；物理合法但尚不可见的索引跳过；合法重复索引重复参与计算。
其它负值的含义需要由接口约定，不能自行当作结束标记。

来源中存在两种坐标基准：标杆使用 `Lo`，某设备版本使用 `Lc*ratio+residual`。
例如 `Lo=31,Lc=7,ratio=4,Lq=4,t=0,residual=0` 时，两者得到的 C 分别为 7 与 6。
这是来源版本的契约差异，不表示该组合已被两个版本共同支持。
辅助计算函数可处理的字段，也不能证明公开入口已支持；来源入口曾忽略或重置部分原始稀疏字段和 `topk_length`。

## 舍入位置与无效行

来源流式计算用 FP32 点积、最大值、分母和输出累加；未归一化指数 `E=exp(z-m)` 在 PV 前转换为输入低精度类型。
分母使用转换前的 E。不能改成“先除分母，再转换概率”并视为相同数值路径。
来源中 `LSE=m+log(l+1e-10)` 的微小常数也是具体数值选择，不能默认为所有接口的要求。
带 sink 的来源流式路径如下，两组 KV 按规定顺序连续共享同一状态，切换组时不能重置或重复加入 sink：

```text
初态：m=sink，l=1，u=0
对每个有效 KV 块：
  m_new = max(m, max(score))
  alpha = exp(m-m_new)
  E = exp(score-m_new)
  l = alpha*l + sum_fp32(E)
  u = alpha*u + PV_fp32(cast_input_dtype(E), KV)
  m = m_new
最终 O = cast_output_dtype(u/l)
```

这是特定数值路径；处理块边界会影响低精度 P 的舍入。

SWA 的来源窗口为固定 128、右对齐：`c=Lkv-Lq+t`，选择 `[max(0,c-127),min(Lkv,c+1))`。
来源约定下，`t<Lq-Lkv` 的无效因果前缀以及 `t>=Lq` 的填充行，O/LSE 均写零；这与有效查询但只有 sink 的结果不同。
无效 KV 必须在分母和概率转换前排除。用有限负数填充 score 不保证其指数为零。

一个边界例子是 `D=512`、Q 全 1、KV 全 -1、`scale=FLT_MAX/512`、`sink=-FLT_MAX`：
一个有效 KV 与 sink 等权时输出为 -0.5；若再混入 63 个同 score 的填充项，输出会接近 -1/65。
接口若接受双精度 scale，还须区分其是否能表示为有限 FP32；例如极大正 scale 与负点积可能产生 -∞，
而正点积或零点积可能产生 +∞ 或 NaN。来源中的 `scale=1e100,Q=1,KV=-1,sink=0`
可得到有限的 O/LSE=0，不能仅因转换溢出就拒绝这类合法输入，也不能把双方均出现 NaN 视为正常数值一致。

## 分片合并

每个非空分片保存局部最大值 `m_i`、分母 `l_i` 和未归一化输出 `u_i`。
以下公式要求各分片不含 sink，由最终归并加入一次：

```text
m = max(sink, max_i m_i)
l = exp(sink-m) + Σ_i exp(m_i-m) · l_i
u = Σ_i exp(m_i-m) · u_i
O = u/l
```

空分片跳过，避免 `-∞-(-∞)`。另一合法安排是在且仅在一个分片加入 sink，此时最终归并不能再加 sink 项。
实数下等价的分片算法不保证低精度数值等价：`alpha*cast(E)` 通常不等于 `cast(alpha*E)`。
先求全局最大值再统一转换可以对齐转换位置，但仍需核对归约次序。
仅拆分 PV 的归约维度，与拆分 softmax 状态不是同一种改变。

## 有区分力的计算用例

保留无序、重复、未来索引、提前 -1、空选择、可见长度小于容量，以及实际选中量填满 K 的场景。
按来源 ratio=4 的选择规则，`Lc>=K+ceil((Lq-1)/4)` 且 `Lo=4Lc+residual`、`0<=residual<4`
可为较早 Q 行提供完整压缩容量；
必须再核对实际索引确实选中这些数据。K=1537 或 8192 可分别跨越 4 或 16 个宽 512 的处理块。
只有物理张量很大，不足以证明长归约链已覆盖。
