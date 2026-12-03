---
type: Operator
title: SparseFlashMLA 数据流与片上复用
description: 共享 KV、查询合并窗口、概率和输出状态的依赖，以及分块容量模型。
tags:
- task.design
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-flash-mla/pipeline.md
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

# SparseFlashMLA 数据流与片上复用

## 数据链

主链为：任务选择 → KV 定位与读取 → QK → 可见性与 softmax → PV → 输出；KV 分片时再归并。
普通 SWA 读取连续窗口，不需要把它伪装成稀疏 gather；metadata 负责调度，不是额外数学运算。

| 数据 | 本算子中的最后消费者 |
| --- | --- |
| 共享 KV | 当前 QK 与 PV，二者均结束后才能复用 |
| P | 对应的 PV；分块输出时包括全部输出列块 |
| alpha | 对应旧输出累加值的重标度 |
| m、l、u | 同一个查询任务的后续 KV 块及最终归一化 |
| LSE 临时数据 | 异步输出完成；不能仅以局部函数结束判断 |
| 1/l | 当前输出所有列块的归一化 |

整段选择一次完成 softmax 时，不需要人为加入跨 KV 块状态。
当前任务与上一任务待输出结果可能同时存在，二者地址、有效形状和归一化因子必须分别跟随各自任务。
旧 u 的消费者结束前不能覆盖它；只应约束真正复用该区域的操作，避免连带阻塞独立 score 计算。
KV 整理先于 QK，不能让它反过来等待本次 QK 的 score 完成。

## 合并查询与窗口复用

把 T 个查询位置、每位置 H 个查询头展开为 M=T*H 行，行坐标为 `t*H+h`。
固定窗口 W=128 时，相邻 T 个查询的 KV 并集至多为 `W+T-1`：
H=1、T=128 时为 255；H=64、T=2 时为 129；H=128、T=1 时为 128。
只合并部分头时，跨查询的物理步长未必仍是完整头连续布局。

对 Q 块 `[q0,qe)`，`qe=min(q0+T,Lq)`，右对齐窗口并集为：

```text
begin = min(Lk, max(0, Lk-Lq+q0-127))
end   = max(begin, min(Lk, Lk-Lq+qe))
```

先处理查询有效性、无效前缀和填充行，再建立矩阵任务；无需计算的行仍须满足零写入约定。

## 与该数据流对应的容量

以 FP32 score、FP16/BF16（2 字节）的 P/KV、FP32 累加为例，M×N score、P、M×D 输出累加、N×D KV 分别占
`4MN`、`2MN`、`4MD`、`2ND` 字节。缓冲份数另乘实际并存数量。
例如 M=128、N=256、D=512：score 为 128 KiB，P 为 64 KiB，输出累加为 256 KiB。
若这三者均双份驻留 GM 临时区，则为 896 KiB/核；这是该方案的算例，不是固定申请量。
同例 Q、KV、P 的低精度容量为 128、256、64 KiB，合计 448 KiB；是否可同层驻留依目标芯片容量决定。
若目标 L0C 仅允许 128 KiB，该输出块不能整体驻留，需要切输出列等重新规划。

分输出列或尾块时，物理行步长仍由完整存储布局决定，不能随当前有效列数缩短。
拆分行处理时，分到零个 Q 行的一侧仍可能承担 KV 整理；计算行划分与读取职责需分开。
PV 开始前，必须确认其消费的全部 P 行已准备好，不能只等待某一行分区。
PV 实际读取的补齐 V 也要有限初始化；P=0 不能抵消 `0*NaN`。

## 容易暴露数据流问题的边界

重点覆盖：零 Q 行但仍承担 KV 读取、无存储 batch 与有效长度零的区别、跨 batch 后的槽位复用、
PV 归约尾块的物理步长、重复页映射，以及 softmax 分片引起的转换次序变化。
alpha、m/l/u 和输出槽位都必须对应同一查询任务及同一 KV 处理代次。
