---
type: Optimization
title: "以调用方负载提示驱动 tiling 分档"
description: "分组或批量算子的分片规模由运行时数据决定、host 选 tiling 时不可知，按单一规模写死会在其它规模下劣化；新增可选入参由调用方给出预期负载规模作为分档输入，提示只参与合法 tiling 之间的选择、不参与合法性校验，缺失时完整回退、失配时须有上界保护，且既有已调优规模的分支原样保留。"
tags: [task.optimization, topic.tiling]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/workload_hint_tiling_dispatch/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:11:02Z"
platforms: ["a3"]
---

# 性能优化策略：以调用方负载提示驱动 tiling 分档

> 本文依据 OptLab 固定提交 `da8be857` 整理。平台范围为 A3。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/workload_hint_tiling_dispatch.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

这里的信息缺口是结构性的：分组规模、每组分片大小由路由或上游数据决定，在 host 执行 tiling 时确实不可知；而 tiling 的参数选择又必须在这个时刻完成。现有做法是按一个代表性规模写死配置，落到别的规模上就失配——小规模时核用不满、大规模时块尺寸不合适。

补齐方式是由调用方在确实掌握先验时传入预期负载规模，host 把它作为分档输入。关键约束有三条：提示只参与在**合法 tiling 之间**的选择，不参与任何合法性校验与数值语义；提示缺失时必须走完整的保守回退；提示与实际不符时性能不得退化到不可接受，因此需要上界保护与兜底分支。另外，新增参数必须在所有调用通路（单算子、图模式、框架适配）同步适配。

## 2. 性能问题模式

同一算子在不同分组规模下性能差异大，且劣化集中在与写死配置不匹配的规模区间；核利用率在这些区间明显偏低。另一种分叉形态：同一形状在不同编译路径下性能分叉且与数据无关——成因常是两条编译路径的模板集合不对齐，某条路径缺该形状的已调优分档、落回通用模板；归档此类问题前先把两条路径的模板集合逐档对齐。仅看到某规模下核用不满不能直接归因于此策略：若调用方也无法提供先验，这条不成立，应改从真实 shape 或运行期信息入手。

## 3. 正确性红线

- 提示**只作性能提示**，不得参与合法性校验、形状推导或数值语义；不传时行为必须与改动前一致。
- 提示入参遵循原 API 校验；合法提示未命中特化分支时回退。
- 既有已调优规模的配置必须完整保留，不得因新分档而劣化。
- 所有调用通路（单算子、图模式、框架适配）必须同步适配，遗漏的通路必须有明确默认值。

## 4. 泛化条件

适用范围以 A3 GroupedMatmul V5 的可选 tuningConfig 负载提示为例。仅在声明支持的调用通路和合法输入之间分档，非法入参沿用公开 API 校验。参见[A3 负载提示路径](../../../operators/aclnn/transformer/gmm/grouped_matmul.md)和[950 接口参数合同](../../../operators/aclnn/transformer/gmm/grouped_matmul_950.md)。

适用：shape 在 host tiling 阶段不可知、调用方确实掌握先验、存在多个合法 tiling 可选、有完整回退。不适用：调用方也没有先验、只有单一合法 tiling，或该算子的分片规模已能从输入张量直接推出。

## 5. 实施步骤

1. 确认负载规模确实在 host 阶段不可知，且调用方掌握可靠先验。
2. 定义提示入参的语义、取值范围与校验规则，明确它不参与正确性判断。
3. 在 tiling 选择处按提示分档，保留既有规模的分支原样不动。
4. 接入上界保护与兜底分支，确保提示失配时性能仍可接受。
5. 在全部调用通路上适配新参数，核对默认值；同时核对编译路径间模板集合的对齐——同一形状在各路径可选的分档须逐档对照，缺失项补齐或显式声明回退。
6. 按规模区间做同口径 A/B，逐区间列出收益与劣化，确认既有最优配置未被影响。

## 6. LLM 前置问题

调用方掌握的先验可靠吗？提示的语义与取值范围是什么、非法值怎么处理？不传提示时的行为是否与改动前一致？既有已调优规模的配置是否原样保留？所有调用通路都适配了吗？

## 7. 验收标准

不传提示时验证默认行为，合法提示未命中特化时验证回退，既有最优规模不劣化、各通路适配完整；原先失配的规模区间核利用率与目标 kernel 同口径实测改善。若提示失配时劣化到不可接受，不保留。

## 检索卡（短卡）

动作：以调用方负载提示驱动 tiling 分档。
适用：shape 在 host tiling 阶段不可知、调用方确实掌握先验、存在多个合法 tiling 可选、有完整回退。不适用：调用方也没有先验、只有单一合法 tiling，或该算子的分片规模已能从输入张量直接推出。
限制：提示**只作性能提示**，不得参与合法性校验、形状推导或数值语义；不传时行为必须与改动前一致。
范围：Host Tiling 的调用方负载提示与模板分档。
检索词：workload_hint_tiling_dispatch、tiling_parameter_selection、task_granularity_mismatch、core_underutilization、shape_sensitivity、end_to_end_time、core_utilization。
机会：采集定位到 task_granularity_mismatch、core_underutilization、shape_sensitivity 位于关键路径，且可通过 end_to_end_time、core_utilization 直接验证改善。
代价：需要维护提示有效范围、特化分流和默认路径，并逐版本核对公开参数合同。
