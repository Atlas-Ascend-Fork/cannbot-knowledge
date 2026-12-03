---
type: Operator
title: 块稀疏注意力在线状态与舍入边界
description: BSA 的 P 转换、在线分母与分子、行因子代际、低精度 LSE 和 scale 预乘风险。
tags:
- task.design
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-attention/vector-epilogue-design.md
  role: primary
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-attention/golden-and-validation.md
  role: supporting
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-attention/optimization-admission-rules.md
  role: supporting
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-attention/device-pipeline-and-reduce-facts.md
  role: supporting
created_at: '2026-10-23T02:44:15Z'
updated_at: '2026-11-17T07:28:29Z'
platforms:
- a2
- a3
---

# 块稀疏注意力在线状态与舍入边界

## 分母与供 PV 的概率

对选中 KV 流逐窗口维护每行最大值 m、指数和 l 及未最终归一化的输出分子 U。
供 PV 使用的 P 转成输入 dtype，但 l 按该精度模式规定的指数值求和；
不能把 FP32 模式的 l 改成对已窄化 P 求和。
每个局部块先单独归一化再直接累加 PV，不等价于整个稀疏集合上的 softmax。

令 `m_new=max(m_old,当前窗口有效 score 的最大值)`，旧状态的修正因子为
`alpha=exp(m_old-m_new)`，方向不能颠倒。首个有效窗口按初始状态处理，避免 `-∞-(-∞)`。
最终 `O=U/l`，`LSE=m+log(l)`。LSE 使用全部有效窗口完成 softmax 更新后的最终 m/l；
O 还须等待对应 PV 与输出累加完成。若 LSE 改写 O 归一化仍使用的 l，则另行等待该消费者。
精度模式的具体中间 dtype 见[语义卡](sparse_attention_semantics_and_dispatch.md#两种数值路径)。

## 多行与延迟消费

每行 m/l/alpha 与其 query 行一一对应。分组处理时要区分组内行号、任务内行号与全局行号；
把后一组的 alpha 错读成第一组因子可能只在多行或第二窗口以后暴露。
归约暂存的改写不能破坏 PV 尚需读取的 P，也不能覆盖待输出的 LSE 或尚在使用的 l。
延迟 PV/rescale 时，alpha 必须与产生该局部输出的在线窗口对应。

## 不可交换的数值变换

- 将 scale 预乘进低精度 Q 或 K，会增加一次量化/舍入；该误差经 exp 影响 O 和 l/LSE。
  这是另一条数值路径，不能因为实数公式等价就当作原精度模式。
- 改变在线组宽、归约树或 P 转换位置，会改变舍入顺序。
- 低精度模式可能要求在 FP16 中完成 log/add 后才将 LSE 转成 FP32，不能由输出 dtype 推断中间精度。

晚出现较大 score、长 KV 累加、多行尾块及 LSE 开关是本算子的区分场景。
O 正常而 LSE 异常可提示检查 l/scratch 复用和精度路径，但仅凭症状不能确定根因。
