---
type: Guide
title: CATLASS 性能优化候选与适用条件
description: 按已验证瓶颈选择组件、布局、计算分担和访存优化候选，明确版本条件、对照方法与风险。
tags:
- task.optimization
- topic.performance.optimization.optimization_overview
status: stable
sources:
- resource: https://gitcode.com/chen-linxin4/cannbot-skills/blob/573e216b8137c2f68e1c0cbb2c71107fbec595e1/ops/catlass-op-test/references/performance_candidates.md
  role: primary
- resource: https://asc.gitcode.com/guide/operator_practice/best_practices/matmul_tuning_cases/matmul_unit_flag.html
  role: supporting
created_at: '2026-11-16T16:22:06Z'
updated_at: '2026-11-19T10:54:27Z'
platforms:
- 'a2'
- 'a3'
- '950'
---

# CATLASS 性能优化候选与适用条件

本指南提供 CATLASS 优化方向的适用条件、对照要求、代价与风险；不定义候选池状态、阶段跳转或验收步骤。
组件能力依赖目标芯片、版本和实现语言。TLA、UnitFlag 等条目须先查证当前实现语言对应接口，不能将 C++ 写法直接用于 DSL。
使用前先依据[瓶颈验证与流水归因](../../../shared/guides/performance_bottleneck_analysis.md)确认根因。

解释或记录候选方案时，须明确说明这些方向都不默认更快，也不保证固定收益。
先定位根因，再选择能够改变该根因的候选；局部改善与完整调用改善分别验证。
生成候选时核对目标芯片及固定版本组件支持；没有支持证据时不生成具体 API 用法或收益承诺。

| 候选方向 | 适用条件 | 对照要求、代价与风险 |
|---|---|---|
| C++ 的 TLA 与非 TLA 组件等价替换 | 瓶颈证据指向组件实现开销，且目标架构及版本存在同一计算语义的两种可用组件；DSL 不适用此分类 | 不预设任一写法更快；对比时保持 TileShape、stage、调度、workspace 和同步协议不变，先核对精度，再验证完整调用收益 |
| 调整 UnitFlag | 当前芯片及组件支持，且存在 MMAD/Fixpipe 同步或重叠问题 | 按对应 API 的成对配置和同步约束测试开关；关闭会改变实际流水，不能作为纯监控开关。分析后在正确配置下比较完整调用，选择精度通过的较优配置 |
| NZ 等布局调整 | 目标组件支持该布局，访问或格式转换是限制因素 | 计入必要布局转换及上下游适配成本；不能只计转换后的计算内核 |
| 量化或 Fixpipe 随路 cast | 固定版本支持，且已确认输出语义及精度要求允许该路径 | 先说明精度和 bit 差异风险，验证后再比较；输出带宽按实际搬出 dtype 计，计入量化、反量化或转换成本 |
| Vector/Cube 分担 | 存在可保持语义的线性加权求和或可拆分计算，另一计算单元有余量 | 计入转换、搬运、归约和同步成本；检查累加顺序、精度、确定性及 batch 变化引起的结果差异，不承诺固定百分比收益 |
| 改善缓存复用与访问 | 实际命中率或带宽低于数据流与纯搬运测速预期 | 比较连续大块搬运、任务走位或可支持的分页策略；流水深度、tile 和热数据范围一起评估。L2 的固定容量比例仅作待验证经验值 |
| 减少冗余指令或同步 | 指令轨迹表明高阶 API、归约方式或 barrier 造成可避免开销 | 替换前核对语义、数值行为和依赖；底层 API 不默认优于高阶 API |

UnitFlag 的公开案例说明其作用是 MMAD 与 Fixpipe 的细粒度同步和重叠；它不证明
所有芯片的 Fixpipe 利用率都会虚高，也不保证被其他关键路径掩盖时仍有整体收益。[^unitflag]

[^unitflag]: [Matmul 高阶 API 开启 UnitFlag](https://asc.gitcode.com/guide/operator_practice/best_practices/matmul_tuning_cases/matmul_unit_flag.html)
