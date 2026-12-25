---
title: 单标杆验证如何选择 CPU 真值或昇腾小算子组合
summary: 生成 Golden 前先核查任务允许的标杆类型。单标杆方案优先高精度 CPU，融合算子可在契约允许时用小算子组合，特殊类型可构造并独立验证 CPU 实现。
use_when:
  - FlashAttention 需要用多个小算子构造参考结果
  - 能否用昇腾小算子拼接做单标杆
  - 非标准数据类型怎么构造参考实现
platforms: [agnostic]
exec_model: []
scope: [host]
tags: [domain/precision, domain/verification, symptom/precision-mismatch, mechanism/accumulator-precision, technique/guard-check]
status: stable
sources:
  - workbench@921c35da7028fe434b68eba1b4c360b1721ecab2:modules/skills/query/asc-harness-query-find-precision-standards/references/benchmark_construction.md
---

# 单标杆验证如何选择 CPU 真值或昇腾小算子组合

## 适用条件

任务允许使用一个更高精度的参考实现作为对照。先确定是否限定 CPU 真值。这些判定和生成方法在主机侧使用，具体平台的类型支持范围及任务限制需单独核对。

## 要点

1. 标准算子优先在 CPU 用更高精度计算，显式核对输入和中间精度。仅将已有输出搬到 CPU 不会提高精度。
2. 允许组合参考时，融合或量化算子可拆成小算子。如注意力依次核对矩阵乘、缩放、掩码、Softmax 和输出乘法，保持任务规定的布局和顺序。
3. 特殊类型缺少成熟实现时，构造 CPU 参考，记录解码、累加和舍入位置，用小规模可手算输入校验。

以矩阵乘为例，把同一份输入值交给被测实现和参考实现，先确定是否需要转置，使用选定的高精度类型在 CPU 计算矩阵积。分别保存原始输入、参考输出和设备结果，避免先将参考输出转换成设备低精度值再计算误差。

组合实现时，对每个中间张量记录形状、计算类型和转换时机。用短序列检查掩码生效的位置，确认归一化轴和缩放因子。若组合路径与被测算子复用同一段有疑问的计算，先用独立的小例子核对这一步。对于自建的特殊类型参考，给出能手工还原的编码和值，检查零、边界和舍入点，再放大样本规模。

## 验证与边界

固定输入、属性、随机种子与实现版本。若采用要求 CPU 高精度真值的标准，昇腾组合结果只能辅助排查。双标杆任务还要保留另一参考，不能自动降级。复测时保留原始输入、参数及判据版本以便重放。

## 来源与关联

- benchmark_construction.md 给出单标杆参考实现的选择顺序和构造示例。
- 参见[真值语义](golden-must-replicate-kernel-semantics.md)、[误差预算](golden-error-budget.md)与[生态精度标准](ops-tolerance-standard.md)。
