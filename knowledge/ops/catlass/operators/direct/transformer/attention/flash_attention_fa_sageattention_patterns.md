---
type: Operator
title: SageAttention 分块平滑量化与归一化
description: K 分块平滑、INT8 QK 补偿、FP16 PV、split 归并和量化误差边界；来源为 Ascend 950。
tags:
- task.design
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/flash-attention/fa-sageattention-patterns.md
  role: primary
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-develop/references/patterns/fa-sageattention-architecture.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-develop/references/patterns/fa-sageattention-recipe.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-develop/references/patterns/fa-sageattention-rules.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-develop/references/patterns/fa-sageattention-precision.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/287b4fd5461bbe1c0e1ae26c9da34dc7596aae41/ops/catlass-op-develop/references/patterns/fa-sageattention-troubleshooting.md
  role: supporting
created_at: '2026-10-22T00:00:00Z'
updated_at: '2026-11-17T07:28:29Z'
platforms:
- '950'
verified:
- by: process:fa-source-cross-check
  at: '2026-10-22T00:00:00Z'
---

# SageAttention 分块平滑量化与归一化

## 算法范围

本卡描述来源中 v1 的 K 平滑、INT8 QK、online softmax 与 FP16 PV 路径。
量化近似的是 `softmax(sm * QK^T + mask) @ V`；量化后的数学参考与未量化注意力需区分。
来源覆盖 Ascend 950，FP16/BF16 输入和 FP16 输出的若干形状；其中 BF16 按 RNE 先转换为 FP16，
该转换属于量化数值路径，不能称为原生 BF16 量化。不据此声明 FP8、varlen、LSE 输出等未覆盖组合已经验证。

## 分块量化与补偿

对于有效行数为 n 的 K 块 j，逐列均值 `μ_j = sum(K_j, axis=row)/n`。
令 `K_s = K_j - μ_j`，来源量化策略为：

```text
sK_j = 127 / max(max(abs(K_s)), max(abs(μ_j)))
Khat_j = round(K_s * sK_j)
sQ = 127 / max(abs(Q_block))
Qhat = round(Q_block * sQ)
S_int = Qhat @ Khat_j^T
S = S_int * sm/(sQ*sK_j) + (Qhat @ μ_j) * sm/sQ + mask
```

这里 Qhat/Khat 是 INT8，点积以 INT32 累加，反量化与补偿以 FP32 计算。
补偿来自 `K = K_s + μ_j`，因此其 sK 因子消去；不能把补偿再除以 sK。
若用反量化后的 `Qhat/sQ` 书写，补偿就是 `sm*(Qhat/sQ)@μ_j`；不能将原始 Q 与 Qhat 的记号混用。
不同 KV 块有不同均值，漏掉补偿会改变跨块相对分数，不能依赖 softmax 的整行平移不变性消去它。

尾 K 块的均值分母是有效行数，padding 不计入均值；有效列外的量化/attention 数据不能进入归一化。
全零块使 scale 分母为零时，需要在量化契约中定义中性编码和 scale，不能直接使用上述除式。
round、饱和与 dtype 转换边界应与当前量化语义一致，不能用一次不同精度转换替代其舍入过程。

## 注意力状态与分片归并

补偿在求该块的最大值和指数之前加入。P 转成 FP16 后参与 PV，输出分子以 FP32 累加。
流水中的 max、sum、分子和修正因子属于同一逻辑 KV 步，分片或延迟消费不能改变其代际对应。

KV 拆分时，仅合并当前查询行有有效 KV 的分片；全空行依接口处理。
每个非空 split 从自身首个有效块初始化，而不是假定首块编号为 0，给出未归一化的 `(m_j, l_j, U_j)`：

```text
m = max_j(m_j)
w_j = exp(m_j - m)
l = sum_j(w_j * l_j)
U = sum_j(w_j * U_j)
O = U / l
```

若 partial 保存的是已归一化输出，归并分子还需乘该片的 l_j，不能直接套用 U_j 公式。
量化准备、注意力计算和可选归并是逻辑依赖，不规定必须对应多少次 kernel 启动。

## Causal 与量化误差

来源 causal 模式采用右下对齐：query 行 i 对应的 KV 可见终点随 `Skv-Sq+i` 变化。
split 从非零 KV 起点开始时，仍用原始逻辑坐标判断可见性，不能用 split 内相对行号重置 mask。
GQA/MQA 的均值和 K scale 属于 KV head，Q scale 属于 query head，映射必须一致。

区分三层结果：未量化高精度注意力、按相同输入转换（含 BF16→FP16）/平滑/量化/补偿及 P 转换模拟的结果、设备结果。
前两者的差异衡量量化误差，后两者的差异帮助定位实现；单一相似度高不证明实现正确。
重点观察均值补偿、尾块有效分母、scale head 对应以及 split 归并，不能把来源中的个别形状和误差数值作为当前验收阈值。
