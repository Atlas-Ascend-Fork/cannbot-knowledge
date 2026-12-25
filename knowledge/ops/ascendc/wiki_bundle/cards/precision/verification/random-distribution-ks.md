---
title: 随机数生成如何用 KS 检验判断单次和批量分布
summary: 独立随机序列逐元素不同不能直接判失败。按指定分布及参数做单样本 Kolmogorov–Smirnov 检验，批量再按试验次数和显著性水平计算通过率门槛。
use_when:
  - 均匀随机数输出与 CPU 随机序列不同
  - KS 检验 p_value 和 alpha 怎么比较
  - N=100 次批量随机分布检验通过率怎么算
platforms: [agnostic]
exec_model: []
scope: [host]
tags: [domain/precision, domain/verification, symptom/precision-mismatch, mechanism/distribution-test, technique/guard-check]
status: stable
sources:
  - workbench@921c35da7028fe434b68eba1b4c360b1721ecab2:modules/skills/query/asc-harness-query-find-precision-standards/references/random_generation.md
---

# 随机数生成如何用 KS 检验判断单次和批量分布

## 适用条件

任务要求检验连续分布，且目标分布与参数已知。要求固定种子复现指定序列时，另按序列契约核验。这些判定和生成方法在主机侧使用，具体平台的类型支持范围及任务限制需单独核对。

## 要点

按均匀分布的上下界、正态分布的均值与标准差或指数分布的尺度参数构造目标累积分布函数。对一维样本执行 KS 检验，保留统计量和 p 值。

本方案取显著性水平 α = 0.01，单次要求 p > α。批量以通过次数除以试验次数 N，要求通过率至少为 `(1-α) - 3.0902 × sqrt(α × (1-α) / N)`。N = 100 时约为 95.93%，至少通过 96 次。

以均匀分布为例，先从生成算子的属性取下界和上界。若目标是区间 [2, 5]，传给检验函数的位置参数为 2，尺度参数为 3。直接使用默认的 [0, 1] 会检验另一个分布。正态分布传入均值和标准差，指数分布以零为起点并传入尺度。缺少分布参数时先查任务定义。

批量时，每次输出对应一次检验。记录分布、参数、样本数、检验统计量和 p 值。不要把一组输出里的元素个数填入批量次数。举例来说，100 次试验中若有 5 次 p 值小于或等于 0.01，则实际通过率为 95%，达不到上述门槛。

## 验证与边界

核对实际次数与公式中的 N、参数和各次样本的独立性。未拒绝原假设无法证明两个分布完全相同。均值、方差等统计量可辅助定位偏差，不能替代指定检验。复测时保留原始输入、参数及判据版本以便重放。

## 来源与关联

- random_generation.md 给出单次和批量检验公式及示例。
- 返回[精度标准选择](golden-tolerance-criterion.md)。
