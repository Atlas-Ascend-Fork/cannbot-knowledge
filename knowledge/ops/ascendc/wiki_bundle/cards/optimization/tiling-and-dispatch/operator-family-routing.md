---
title: 算子族选型先拆融合计算单元，再确定实现路径
summary: 外层名称会掩盖内嵌 MatMul、归约或重复写入。逐单元核对目标架构、数据流和模板条件，先定算子族和分块，只有最终方案仍使用 SIMT 才继续查线程级优化。
use_when:
  - 融合算子里有 MMAD，外层却是 FlashAttention 或 MC2 通算融合
  - MatMul、BatchMatMul、matmul_all_reduce 该查哪份优化指南
  - Softmax、Scan、TopK、卷积、Transpose、Exp 的算子族选型
platforms: [agnostic]
exec_model: []
scope: [host, kernel]
tags: [domain/tiling, symptom/perf-regression, mechanism/pipe-dependency, technique/probe]
status: stable
sources:
  - workbench@921c35da7028fe434b68eba1b4c360b1721ecab2:modules/skills/query/asc-harness-query-find-optimization-patterns/SKILL.md
---

# 算子族选型先拆融合计算单元，再确定实现路径

## 适用条件

需要按源码、公式或热点选优化参考时使用。先核对精确芯片、构建目标、输入布局和版本。分类方法通用，专题中各实现的架构范围和实测范围分别核对。

## 要点

从工作区 `.asc_harness/resources/wikis/optimization/index.md` 的算子分类表进入。先把每个计算单元的输入、输出、归约轴和执行引擎列出来，逐项记录对应族和所选路径。同一算子的不同变体共享入口，但只有调用约定、模板和功能分支都匹配时，才能把一个变体的实现当作另一个变体的依据。

- 矩阵乘和批量矩阵乘查 MatMul，矩阵乘与集合通信融合时保留 MC² 主族，同时对内嵌矩阵乘分别核对基本块、布局、尾块、写回与同步。改用底层矩阵乘流水和把计算改写成向量链是两种不同选择。
- 注意力查 FlashAttention，先区分数学语义、流水和目标用例实际派发。Softmax 按归约查 Reduce，前缀累积查 Scan。AddRelu 可能同时包含广播和逐元素激活。运行时索引决定地址时继续区分聚集读和散射写。
- 形状变换查 Conversion，卷积查 Conv，排序类先确认已覆盖的具体变体。查完主族再按瓶颈叠加双缓冲、片上常驻、尾块或小形状固定开销分析。仅看到 asc_vf_call 无法区分 SIMD 和 SIMT，还要看目标函数修饰和线程索引。

## 验证与边界

用同一用例核对源码调用点、实际派发、流水占比与逐核耗时。遇到未收录的族或未能证明共享实现的变体，记录缺口和验证方案。没有同条件测量时只报告候选及其前提，不给出收益承诺。

## 来源与关联

- SKILL.md 提供算子族映射、融合拆分及 SIMT 选路顺序。
- 参见[数据依赖访问](indexed-access-routing.md)、[广播选型](broadcast-path-selection.md)和[VF 范例选择](../compute-efficiency/regbase-vf-selection.md)。
