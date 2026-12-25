---
title: 非计算搬移逐位一致与跨位宽整数精确相等怎么区分
summary: 纯搬移要求相同表示时逐位核对，整数计算若允许绝对误差为零，则可跨位宽逐元素比数值。两种比较都应先检查形状，避免广播或浮点容差掩盖错误。
use_when:
  - 纯数据搬移与 Golden 有少量 bit 不同，能用 atol 放行吗
  - int8 输出与 int64 标杆数值完全相等但位宽不同
  - bitwise match 遇到正负零或 NaN
platforms: [agnostic]
exec_model: []
scope: [host]
tags: [domain/precision, domain/verification, symptom/precision-mismatch, mechanism/integer-width, technique/guard-check]
status: stable
sources:
  - workbench@921c35da7028fe434b68eba1b4c360b1721ecab2:modules/skills/query/asc-harness-query-find-precision-standards/references/non_compute.md
  - workbench@921c35da7028fe434b68eba1b4c360b1721ecab2:modules/skills/query/asc-harness-query-find-precision-standards/references/integer_compute.md
---

# 非计算搬移逐位一致与跨位宽整数精确相等怎么区分

## 适用条件

对纯搬移和整数计算的输出做精确比较。先确定任务是否要求相同类型和位表示。这些判定和生成方法在主机侧使用，具体平台的类型支持范围及任务限制需单独核对。

## 要点

- 纯搬移要求逐位一致时，核对形状、dtype 和对应元素的字节。某一位不同就失败。对 Cast，先按目标类型和舍入方式算出预期输出，再比对应位。
- 整数计算若允许逐位一致或绝对误差为零，int8 与 int64 的值逐元素相等即可满足后一条件。计算差值要避免窄类型溢出，不应转为低精度浮点。
- 批量报告保留每例结果、通过数、总数及失败位置，不能用平均误差替代逐元素要求。

例如从源张量裁出一段连续数据，先按同一组起点和长度在参考端构造预期输出。若实际结果和参考结果形状不同，直接报告形状不匹配。形状相同但元素类型不同，也不能按逐位一致通过。形状与类型相同时，按相同的逻辑元素顺序取每个元素的全部字节，任一字节不同就把该元素计入不匹配数。

整数例子中，输出 [1, 2, 3] 与高位宽标杆 [1, 2, 4] 的最大绝对误差为 1，最后一项不相等。即使前两项完全一致，此例也失败。若标杆改成 [1, 2, 3]，位宽仍然不同，但三个位置的差均为零，适用于允许跨位宽数值相等的判据。

## 验证与边界

正零和负零的数值相等但符号位不同。相同 NaN 位模式可以逐位相同。仅用数值相等函数无法验证上述位模式。输出类型本身违反任务契约时，数值一致也不能免除类型检查。

## 来源与关联

- non_compute.md 说明非计算类的逐位要求。
- integer_compute.md 说明整数计算的两种通过条件。
- 另见[确定性与逐位等价](determinism-bitwise-equivalence.md)。
