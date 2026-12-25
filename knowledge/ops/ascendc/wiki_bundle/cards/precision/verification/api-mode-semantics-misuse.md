---
title: "枚举与模式参数语义选错被饱和区掩盖的定向排查与修正"
summary: "比较掩码、Select、Reduce 模式或 Cast 舍入枚举选错时，常规用例常被饱和区或等价分支掩盖，仅在特定属性符号与混合数据组合下暴露；须构造暴露区最小用例并对照 SDK 源码核实模式真实语义。"
use_when:
  - "大部分用例精度通过，仅在特定负阈值、特殊标志位或混合分支输入组合下突然出错"
  - "怀疑 asc_select、reduce mode 或 asc_cast 舍入枚举参数语义理解与 SDK 实际实现不符"
platforms: [a2, a3, 950]
exec_model: [simd, regbase]
scope: [kernel]
tags: [domain/precision, domain/verification, symptom/wrong-result, mechanism/api-difference, technique/probe, api/asc_select, api/asc_cast]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/debug/asc-harness-debug-diagnose-precision/patterns/api-mode-semantics-misuse.md"
---

# 枚举与模式参数语义选错被饱和区掩盖的定向排查与修正

## 适用条件

# API 误用：枚举/模式语义选错（被掩盖的 Select 类错误）

根因类别：**API 误用**（非数值精度）。

### 形态指纹

- 大部分用例通过，**仅在特定属性符号/数据模式组合下暴露**（如负 threshold + 混合分支数据）；
- 错误平时被饱和区或等价分支掩盖（如激活函数饱和区内两分支结果恰好相等，选错也不暴露）；
- 实现对不上 DESIGN 锁定的模式；代码注释声称"平台仅支持某模式"但与 SDK 事实不符；
- 多发于：asc_select/比较接口的掩码、reduce 的 mode、asc_cast 的 asc_cast_round_mode 等枚举参数。

## 要点

### 根因机理

枚举模式的语义差异理解错误。

### 反例（像但不是）

- 所有数据模式、所有属性取值都错 → 不是"被掩盖的 mode 错误"，查主逻辑；
- 只在大输入幅度时错 → 更像 fp16-overflow。

### 形态指纹

- 大部分用例通过，**仅在特定属性符号/数据模式组合下暴露**（如负 threshold + 混合分支数据）；
- 错误平时被饱和区或等价分支掩盖（如激活函数饱和区内两分支结果恰好相等，选错也不暴露）；
- 实现对不上 DESIGN 锁定的模式；代码注释声称"平台仅支持某模式"但与 SDK 事实不符；
- 多发于：asc_select/比较接口的掩码、reduce 的 mode、asc_cast 的 asc_cast_round_mode 等枚举参数。

### 验证方法

1. 对照 DESIGN/需求文档锁定的模式值，确认实现是否一致（不一致即重大嫌疑）；
2. **构造能区分模式语义的最小用例**：让差异暴露而不是被掩盖（比较接口与 asc_select 之间夹向量运算 + 混合 mask 分布；数据落在饱和区会掩盖错误，需选暴露区数据）；
3. 扫描触发条件矩阵（属性符号 × 数据模式），找到暴露边界；
4. 查 Ascend C API 参考实现确认两个模式的真实语义（不轻信代码注释——"平台仅支持某模式"类注释常与事实不符）；impl 变体目录以 `scripts/lookup_arch_variant.sh` 确认的生效变体为准，非生效变体（如 dav_c100）的 assert 断言不构成证据。

**修复只需改枚举常量**；不要为未经实证的"repeat 限制"类假设添加结构性样板（分块/分 repeat 循环）——样板必须建立在实证的限制之上。同时删除/修正误导性注释，并把该 API 的语义差异记入团队 API 陷阱清单。

## 验证与边界

### 验证方法

1. 对照 DESIGN/需求文档锁定的模式值，确认实现是否一致（不一致即重大嫌疑）；
2. **构造能区分模式语义的最小用例**：让差异暴露而不是被掩盖（比较接口与 asc_select 之间夹向量运算 + 混合 mask 分布；数据落在饱和区会掩盖错误，需选暴露区数据）；
3. 扫描触发条件矩阵（属性符号 × 数据模式），找到暴露边界；
4. 查 Ascend C API 参考实现确认两个模式的真实语义（不轻信代码注释——"平台仅支持某模式"类注释常与事实不符）；impl 变体目录以 `scripts/lookup_arch_variant.sh` 确认的生效变体为准，非生效变体（如 dav_c100）的 assert 断言不构成证据。

**修复只需改枚举常量**；不要为未经实证的"repeat 限制"类假设添加结构性样板（分块/分 repeat 循环）——样板必须建立在实证的限制之上。同时删除/修正误导性注释，并把该 API 的语义差异记入团队 API 陷阱清单。

## 来源与关联

- 原始参考：[`api-mode-semantics-misuse.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/debug/asc-harness-debug-diagnose-precision/patterns/api-mode-semantics-misuse.md)（CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](golden-error-budget.md)。
