---
title: 数据依赖寻址先分 Gather 读与 Scatter 写，再分析重复目标
summary: 访问地址由索引张量决定时，先区分不规则读写。多个来源修改同一位置时，按归约顺序、冲突分布和暂存成本选择目标所有权、分组或直接写入。
use_when:
  - Gather Scatter 数据依赖寻址与重复写入如何选择路径
  - indices 或 offsets 决定地址，看起来却像逐元素运算
  - ScatterAdd 用原子更新后浮点结果不稳定
platforms: [agnostic]
exec_model: []
scope: [host, kernel]
tags: [domain/tiling, symptom/perf-regression, mechanism/core-imbalance, technique/probe]
status: stable
sources:
  - workbench@921c35da7028fe434b68eba1b4c360b1721ecab2:modules/skills/query/asc-harness-query-find-optimization-patterns/references/common/indexed_write_reduction.md
  - workbench@921c35da7028fe434b68eba1b4c360b1721ecab2:modules/skills/query/asc-harness-query-find-optimization-patterns/SKILL.md
---

# 数据依赖寻址先分 Gather 读与 Scatter 写，再分析重复目标

## 适用条件

当输入索引或偏移在运行时决定读写位置时使用。融合算子仍保留自身主族，只要存在多个源写入同一位置，就补充检查归约和覆盖的语义。

## 要点

先判断落点能否从形状和固定步长推出。运行时索引控制源地址时，查随包 Wiki 的 `optimization/references/gather/guide.md`，比较直接聚集、转置和整段载入的代价。索引控制目的地址时，先读 `optimization/references/common/indexed_write_reduction.md`，不要仅按输出形状套用逐元素搬运。

把每次写入拆成目标地址、源顺序和值。记录初始输出、覆盖或加乘归约、累加类型、转换和舍入位置。统计更新总数、唯一目标数、最热目标的更新次数，并分别观察顺序、随机与热点集中的索引分布。相同输出形状可能对应完全不同的冲突成本。

如果每个目标可高效枚举来源，比较把目标交给唯一执行单元处理的方案，注意重复扫描和负载倾斜。如果允许改变顺序，可比较先按目标暂存分组再由所有者写回的开销。直接并行写入还要选择冲突消解方法。仅在目标和按轴语义匹配时，才继续查 DAV_3510 的 Scatter 分册，不能把这些实现直接用于 ScatterNd。

## 验证与边界

原子操作避免单次更新被拆开，浮点归约顺序仍可能变化。要求确定性时按参考实现检查顺序和结合方式。比较重复目标、全唯一和热点集中用例的数值结果、临时空间与分核耗时。

## 来源与关联

- indexed_write_reduction.md 提供冲突统计、顺序要求和路径比较。
- SKILL.md 区分索引读写和按轴散射的适用范围。
- 参见[任务归属与向量化](scatter-task-ownership-vec.md)。
