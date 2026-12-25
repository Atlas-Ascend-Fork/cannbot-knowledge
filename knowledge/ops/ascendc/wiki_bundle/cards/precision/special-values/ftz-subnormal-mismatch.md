---
title: "指令级 FTZ 与 subnormal 边界系统性精度偏差的定位与避让"
summary: "常规输入全对而极端小值窗口出现系统性刷零偏差时，须区分指令级 FTZ 行为，用独立探针核实 Exp 与 Mul 对 subnormal 的差异后再做数学等价避让重构，禁止笼统宣称硬件豁免。"
use_when:
  - "常规输入数值全部通过，仅在极端输入区间（如 fp32 的 exp(z) 当 z 落在 (-104, -87.3)）系统性失败"
  - "异常窗口内成百上千元素相对误差接近 1，NPU 实测为 0 而 CPU Golden 为有限非零值"
  - "出现大数乘以 subnormal 中间量应得有限正常值、但 kernel 结果被刷零的现象"
platforms: [a2, a3, 950]
exec_model: []
scope: [kernel]
tags: [domain/precision, symptom/precision-mismatch, mechanism/ftz, technique/probe]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/1957a528696c71f2c77d4815426626722b2024f2/modules/skills/debug/asc-harness-debug-diagnose-precision/patterns/ftz-subnormal-boundary.md"
---

# 指令级 FTZ 与 subnormal 边界系统性精度偏差的定位与避让

## 适用条件

适用于 Ascend NPU 上涉及指数、对数、乘除等浮点链路且在极端边界用例暴露系统性精度差异的算子排查。进入本模式前，须先确认误差并非由常规区间公式错误、地址越界或随机同步竞争引起。

## 要点

1. **识别核心形态指纹**：误差严格集中在极端输入窗口，常规值全对；窗口内失败呈成片系统性分布（`actual = 0` 而 Golden 为有限正常数或 subnormal），而非孤立单点的 1-ULP 刀锋抖动。典型放大链路是 `±FLT_MAX` 级别操作数与 subnormal 中间结果相乘，CPU 侧（SLEEF/libm）保留 subnormal 得到有限正常值，而设备侧中间值已被刷零。
2. **理解指令级 FTZ 机理而非“整机刷零”误判**：NPU 的非规格化数刷零（FTZ）是**指令级**行为，不是整个向量单元一刀切。具体而言，`Exp` 等超越指令会对 subnormal 输出刷零，但 `Mul` 等基础运算在真机实测中能够保留 subnormal 输入与输出（例如 `exp(-87.4)` 经 `Mul` 路径可产出 `1.1036e-38` 并与 CPU 逐位一致）。因此“硬件物理上无法保留 subnormal”的笼统结论并不成立。
3. **两步探针验证（定性硬件差异前必走）**：
   - 第一步：严格按 Golden 的数学公式与运算顺序核对实现，排除逻辑顺序错误并确认常规区间全对；
   - 第二步：构造单指令最小探针，使 `exp(z)` 落入 `(-104, -87.3)` 窗口，分别观测 `Exp` 与 `Mul` 对 subnormal 的实际输出，定位究竟是哪一条指令发生刷零。
4. **数学等价避让重构**：优先通过改写表达式防止中间结果落入 subnormal 窗口。例如 `x * sigmoid(z)` 形态，可利用 `e = exp(|z|)` 恒大于等于 1 的性质，在 `z >= 0` 分支计算 `x * e / (1 + e)`、在 `z < 0` 分支计算 `x / (1 + e)`，全程保持规格化数区间且数学等价。若项目存在设计文档，重构前须确认不偏离既定设计约束。

## 验证与边界

定界与修复后，须同时使用原失败极端边界集、常规分布用例与 `0 / ±Inf / NaN` 特殊值集在正式校验器上全量回归。反例区分：偶发单元素 1-ULP 差异属于 Golden 数学库噪声或舍入边界，不走本卡；同一输入重复运行结果不一致属于同步缺失或未初始化内存问题，应转向同步与内存排查。

## 来源与关联

- 来源文档：`ftz-subnormal-boundary.md`（https://gitcode.com/ascendc-agent/workbench/blob/1957a528696c71f2c77d4815426626722b2024f2/modules/skills/debug/asc-harness-debug-diagnose-precision/patterns/ftz-subnormal-boundary.md）。
- 精度验收口径与多输出比较器选型见 [算子精度验收标准选择与量化反量化多输出分别判定指南](../verification/golden-tolerance-criterion.md)。
