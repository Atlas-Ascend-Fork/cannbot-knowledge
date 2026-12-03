---
type: Guide
title: 精度策略
description: CATLASS 标杆生成、定向精度验证和全量验收共用的精度判定规则。
tags:
- task.design
- topic.implementation.pipeline
status: stable
sources:
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/workflow/precision-policy.md
  role: primary
- resource: https://gitcode.com/cann/cannbot-skills/blob/4950cbd7c45e0d44cb8ec52598edf53cdc7f16ca/ops/catlass-linear-attention-workflow/references/precision-policy.md
  role: supporting
created_at: '2026-09-18T00:00:00Z'
updated_at: '2026-11-17T14:51:43Z'
platforms:
- a2
- a3
- '950'
verified:
- by: process:content-equivalence-check
  at: '2026-09-18T00:00:00Z'
---

# 精度策略

本规则由 02 标杆生成、04 定向精度验证和 05 全量验收共同使用。具体阈值只从当前工程冻结的
`reference/precision-policy.json` 读取，不在本文重复维护。

## 判定规则

1. 核对全部输出的名称、shape 和 actual 原始 dtype。
2. 先按冻结接口和精度策略校验有效区域内的非有限值语义。未允许的 NaN、正负 Inf 直接失败；
   允许的非有限值必须与 golden 在对应位置一致：NaN 对应 NaN，Inf 的符号一致，有限值与非有限值不能互相替代。
   golden 也必须符合接口，不能因为 actual 与错误的 golden 一致就通过；golden 或精度策略与冻结接口不一致时，返回标杆阶段修正。
3. 非有限值语义校验通过后，仅在双方均为有限值的位置按以下公式逐元素比较：

   ```text
   abs(actual - golden) <= atol + rtol * abs(golden)
   ```

4. 全局和各必需分区的 `matched_ratio` 以有限值比较位置为分母，必须达到工程精度策略中的对应阈值。
5. 全局和各必需分区的 `max_abs` 仅由有限值误差计算，必须不超过对应 dtype 的 `max_abs_limit`。
6. 非有限值语义错误是独立失败项，不能被 `matched_ratio` 容差掩盖。某分区没有有限值比较位置时，
   数值误差指标记为“不适用”，仍须通过非有限值语义、区域覆盖和接口边界检查，不得把空集合误记为数值比较通过。
   所有输出和必需分区均满足适用要求才判定通过。

## 指标职责

`matched_ratio` 和 `max_abs` 是默认数值门禁。`MERE`、`MARE`、`max_ulp` 和 `error_count`
用于定位误差；只有策略显式启用 `strict_ulp` 时，`max_ulp` 才成为门禁。

## 比较输入

| 输入 | 内容 |
|---|---|
| `expected_outputs` | 每个输出的 shape、dtype 和 `required_regions` |
| `actual` / `golden` | 实际输出和标杆输出 |
| `valid_masks` | 参与比较的有效区域 |
| `regions` | tail、boundary、critical 等具名分区 |

actual 必须保留设备输出的原始 dtype；数值计算使用足以保留标杆精度的类型。
没有必需分区时，`required_regions` 必须显式填写空列表。
非有限值的允许条件、位置及传播/拒绝行为由接口确认、精度策略冻结，不在验证时临时放宽。
接口约定拒绝的输入按异常行为校验，不作为数值比较用例。

## Stage 与整算子检查

Stage 中间结果和整算子输出使用同一比较规则。tail、boundary 和 critical 分区使用工程策略配置的
重点分区阈值。缺少输出约定、有效区域或必需分区时返回 `CONFIG_ERROR`；输出名称、shape、dtype
或数值不符合要求时返回 `FAIL`；全部输出及分区通过时返回 `PASS`。

报告记录用例、输出、分区、阈值、非有限值语义校验、有限值比较数量、`matched_ratio`、`max_abs` 和诊断指标。
