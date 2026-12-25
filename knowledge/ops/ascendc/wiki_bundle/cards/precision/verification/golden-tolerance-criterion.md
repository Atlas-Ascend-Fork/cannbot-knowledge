---
title: "算子精度验收标准选择与量化反量化多输出分别判定指南"
summary: "先核对任务指定的正式校验器与标准版本，再按随机分布、纯搬移、整数计算、浮点计算与量化反量化五类语义分别为每个输出选择对应判据，缺少正式依据时列出待确认项而不自设阈值。"
use_when:
  - "算子开发或泛化测试阶段需要确定精度验收口径，但手头只有 dtype 没有明确判据"
  - "算子同时包含 FP16 转 INT8 量化输出与浮点缩放因子输出，需要区分比较器"
  - "怀疑测试脚本套用了错误容差导致假通过或假失败，需要核对判定决策树"
platforms: [agnostic]
exec_model: []
scope: [host]
tags: [domain/precision, domain/verification, mechanism/relative-error, technique/guard-check]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/921c35da7028fe434b68eba1b4c360b1721ecab2/modules/skills/query/asc-harness-query-find-precision-standards/SKILL.md"
  - "https://gitcode.com/ascendc-agent/workbench/blob/921c35da7028fe434b68eba1b4c360b1721ecab2/modules/skills/query/asc-harness-query-find-precision-standards/references/quantization.md"
---

# 算子精度验收标准选择与量化反量化多输出分别判定指南

## 适用条件

适用于平台无关的 Ascend C 算子测试设计与精度回归口径核对。正式任务已提供校验器脚本或契约文档时，始终以正式校验器与对应版本为最高准绳；以下分流用于确认缺失口径或核查多输出场景下的比较器选型。

## 要点

1. **先定正式来源，禁止凭 dtype 自行拍板阈值**。进入任何比较器选型前，先确认任务契约给出的 Golden 生成来源、校验器版本、公式与特殊值规则；仅凭输出类型（如 FP16 或 INT8）不能单独决定 `rtol`/`atol` 数值，缺少依据时须输出误差事实并向调用方列明待确认项。
2. **五类算子语义的比较器分流顺序**：
   - **随机数生成类**：先明确验收目标是统计分布还是固定序列；若验收分布特性则采用 KS 检验等分布统计判据，而非逐元素比对；
   - **纯搬移与无算术重排类**：采用逐位一致（bitwise exact）判定；若涉及不同类型间 Cast，先按目标接口的精确舍入与饱和语义构造目标类型真值，再做比对；
   - **纯整数计算类**：采用整数精确比较（零误差）；若整数输入在内部经由浮点指令计算（如整数提升为 FP32 再开方），数学上不存在逐比特等价保证，不得强套逐位一致；
   - **浮点计算类**：明确区分混合容差（同时检查误差上限与达标元素比例）与平均/最大相对误差口径，并核对分母极小值与 `NaN`/`Inf` 的短路处理规则；
   - **量化与反量化类**：必须按每个输出张量分别选定判据。例如单标杆方案中，FP16 转 INT8 的量化输出比对整数精确值（或契约允许的 ±1 舍入容差），INT8 转 FP16 的反量化输出按 FP16 混合容差同时检查匹配率与误差上限；先核实 scale、zero-point、舍入模式与饱和策略，避免把普通 Cast 误当量化。
3. **多输出算子逐项建档**。若同一算子同时输出低精度量化值与浮点动态 scale，必须分别为两个输出登记类型、参考生成路径、比较公式与阈值，严禁全输出共用一套阈值。

## 验证与边界

验收交付时须逐输出记录所采用的判据名称、公式、阈值、特殊值规则、适用条件与来源版本。若正式评测规范要求双标杆（如 FP64 与同精度标杆联合判定）或其他自定义度量，按正式规范执行；辅助自写脚本只用于定位误差形态，不能替代正式校验器宣布通过。

## 来源与关联

- 来源文档：`SKILL.md`（https://gitcode.com/ascendc-agent/workbench/blob/921c35da7028fe434b68eba1b4c360b1721ecab2/modules/skills/query/asc-harness-query-find-precision-standards/SKILL.md）与 `quantization.md`（https://gitcode.com/ascendc-agent/workbench/blob/921c35da7028fe434b68eba1b4c360b1721ecab2/modules/skills/query/asc-harness-query-find-precision-standards/references/quantization.md）。
- 极端输入 subnormal 窗口系统性误差排查见 [指令级 FTZ 与 subnormal 边界系统性精度偏差的定位与避让](../special-values/ftz-subnormal-mismatch.md)。
