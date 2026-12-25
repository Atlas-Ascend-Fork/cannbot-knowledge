---
title: FP16 等浮点混合容差同时检查匹配率和最大绝对误差
summary: 按输出类型取 atol 和 rtol，先算逐元素通过率，再核对最大绝对误差硬上限。即使 99.2% 元素符合容差，只要一个元素超过上限，整例仍失败。
use_when:
  - FP16 浮点计算的精度验收标准是什么，atol 和 rtol 参考值是多少
  - matched_ratio 大于 0.99 但 max_abs_error 为 0.5
  - FLOAT8 E5M2 的 32×ULP 怎么算
platforms: [agnostic]
exec_model: []
scope: [host]
tags: [domain/precision, domain/verification, symptom/precision-mismatch, mechanism/relative-error, technique/guard-check]
status: stable
sources:
  - workbench@921c35da7028fe434b68eba1b4c360b1721ecab2:modules/skills/query/asc-harness-query-find-precision-standards/references/float_compute.md
---

# FP16 等浮点混合容差同时检查匹配率和最大绝对误差

## 适用条件

任务明确使用本表的浮点单标杆混合容差时适用。表中数值只代表所引版本，不能替换正式校验器或其他标准。这些判定和生成方法在主机侧使用，具体平台的类型支持范围及任务限制需单独核对。

## 要点

每个元素检查 `abs(actual - golden) ≤ atol + rtol × abs(golden)`。用通过元素数除以总元素数得到 matched_ratio。整例还要同时满足 `matched_ratio ≥ required_matched_ratio` 和 `max_abs_error ≤ max_abs_error_limit`。

| 数据类型 | FLOAT16 | BFLOAT16 | FLOAT32 | HiFLOAT32 | FLOAT8 E4M3 | FLOAT8 E5M2 |
|---------|---------|----------|---------|-----------|-------------|-------------|
| **rtol** | 2^-9 (1.95e-3) | 2^-6 (1.56e-2) | 2^-10 (9.77e-4) | 2^-9 (1.95e-3) | 2^-2 (0.25) | 2^-1 (0.5) |
| **atol** | 2^-9 (1.95e-3) | 2^-6 (1.56e-2) | 2^-16 (1.53e-5) | 2^-10 (9.77e-4) | 2^-4 (0.0625) | 2^-3 (0.125) |
| **required_matched_ratio** | 0.99 | 0.99 | 0.99 | 0.99 | 0.99 | 0.99 |
| **max_abs_error_limit** | 1e-1 or 32*ULP | 1e-0 or 32*ULP | 1e-2 or 32*ULP | 1e-1 or 32*ULP | 1e-0 or 32*ULP | 1e-1 or 32*ULP |

> `max_abs_error_limit` 中 "A or B" 表示取两者中较宽松（较大）者作为上限。
>
> **ULP**（Unit in the Last Place）取各 dtype 在数值 1.0 处的末位单位精度，各 dtype 取值如下：
> - FLOAT16: 2^-10 (≈9.77e-4); BFLOAT16: 2^-7 (≈7.81e-3); FLOAT32: 2^-23 (≈1.19e-7)
> - HiFLOAT32: 2^-24 (≈5.96e-8); FLOAT8 E4M3: 2^-3 (0.125); FLOAT8 E5M2: 2^-2 (0.25)
>
> 以 FLOAT8 E5M2 为例：`max_abs_error_limit = max(1e-1, 32 × 2^-2) = max(0.1, 8.0) = 8.0`。

## 验证与边界

FP16 的上限为 max(0.1, 32 × 2^-10) = 0.1。125 个元素有 124 个满足容差，匹配率为 99.2%，另一个绝对误差为 0.5 时整例失败。接近零时重点检查 atol。空张量、NaN、Inf 的处理以任务为准。仅传 atol 和 rtol 无法表达整例双条件。

## 来源与关联

- float_compute.md 给出混合容差、六种类型的阈值和 ULP 取法。
- [相对误差标准](ops-tolerance-standard.md)使用另一套公式，勿混用阈值。
