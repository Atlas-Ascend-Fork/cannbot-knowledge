---
type: Optimization
title: "跨块部分和按二进制进位在线归并"
description: "流式归约以进位槽合并等长的连续块区间，并按固定顺序收束非二次幂尾部。"
tags: [task.optimization, topic.implementation.pipeline, topic.programming_model.execution_unit.cube, topic.tiling, topic.implementation.synchronization, topic.precision]
status: draft
sources:
- resource: https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/carry_layer_online_partial_merge/strategy.md
  role: supporting
created_at: "2026-12-01T11:21:31Z"
updated_at: "2026-12-09T03:17:49Z"
platforms: ["950"]
---

# 性能优化策略：跨块部分和按二进制进位在线归并

> 本文依据 OptLab 固定提交 `da8be857` 整理。本卡按 950 平台归档。应用前须结合目标算子的接口与实现核对正文所列适用条件。当前为草案，证据以正文及固定来源为准。机制分析用于提出优化候选，源库历史案例的结果仅适用于其原有条件。迁移到目标算子前，按正文边界复核正确性、精度与性能。

> 固定的 OptLab 条目是本卡直接整理来源；其[重构前正文](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/atomicity_sources/carry_layer_online_partial_merge.md)提供拆分出处（机制先验）。原始上游和目标设备验证须分别核对。

## 1. 原理

单块长度受片上容量与归约算法上限的双重约束，长归约只能跨块累加。三条路线相比：整段全载（大轴不可行）；顺序累加到同一累加器（跨块加法的依赖链随块数线性变长，中间结果反复写回）；**二进制进位归并**（本条）。

进位归并的做法：把块序号映射成层号，规则固定且可复现——层号由序号的进位位置决定，直观上是「块序号每进位一次、并入的深度加深一层」。每写第 n 层前，必须先把低层已存的部分和并入该层；只与已占用且覆盖此前相邻区间的低层合并，读完标记该层为空。非二次幂结束时可能有多个占用槽，按原区间先后确定性合并；只有证明非幂部分确实折入且全覆盖时才可直接取单根。空间为对数层，每层只存一个部分和。

保持原块内算法，尾块只归约有效元素。块内折叠调整需单独对照。

## 2. 性能问题模式

- 累加段呈「每块一次加回同一地址」的读后写停顿，单位元素周期随块数上升。
- 中间结果反复写回片上缓冲，写回事务量明显放大。
- 收尾段（把各块部分和再合并一遍）的耗时随块数线性增长。
- 反向：块数只有一两块时无收益；若瓶颈在搬运或核间同步，改进位结构不改变总时长。

## 3. 正确性红线

- 层号与写入顺序必须严格：写高层前先并入低层；顺序错会读到未完成的层，归约值错误。
- 合并次序改变浮点舍入：求和类须与参考实现逐用例比对；重复运行确定性与逐位匹配原累加顺序是两项不同约束。合同固定原顺序或指定结果位型时须以该合同验收，否则回退。
- 层与层之间不得互相覆盖：每层固定步长、槽位独占；源区可被覆写的接口须确认读序安全。
- 尾块折叠点必须按真实尾长推导，不得用完整块的值覆盖；尾块与非幂右半区的折入关系必须与主机侧参数逐值等价，用穷举用例固化。
- 长度与偏移用宽整型并以商余式表达，防止超大轴溢出。

## 4. 泛化条件

适用：单块长度受片上容量或归约算法上限约束、必须跨块累加；跨块发生在流式阶段（跨分块或跨面板）。矩阵语境：流式尾段的跨分块归约、非矩阵侧的长轴跨块累加。

不适用：块数很少；累加顺序被精度或确定性契约硬约束且无法固定；片上缓冲放不下对数层缓存。

边界：与 [reduction_tree_fixedpoint（A3）](../cv_a3/reduction_tree_fixedpoint.md) / [reduction_tree_fixedpoint（950）](reduction_tree_fixedpoint.md) 的分流——那条是「每块结果存不同偏移 + 循环外一次树形合并 + 用定点事件替代全排空」，治的是**同步开销**；本条是「边流边在线归并 + 对数层缓存」，治的是**跨块累加的依赖链深度与收尾扫描**。分流判据：瓶颈是每块后全排空的同步开销走那条；瓶颈是累加依赖链随块数线性变长、或收尾需要再扫全部槽位走本条。两条可叠加（存树与在线进位是不同层级的组织方式），同时套用前须核对缓冲预算。与 [vector_reduction_fold_structure（源库）](https://gitcode.com/greatsunmoon/ascendc-causal-strategy-harvest/blob/da8be857f5e1e88fead00462de39e1d66ddb285b/knowledge/strategy_library/strategy_libraries/cv/strategies/common/vector_reduction_fold_structure/strategy.md) 的分流——那条治块内多路部分和与写回停顿，本条治块间累加；块内二分折叠加块间进位归并是常见组合。

## 5. 实施步骤

1. 明确有效块数与空输入语义，记录每层的占用状态和连续区间。
2. 分配按目标对齐的对数个部分和槽；每次插入一个完整或真实尾块的部分和。
3. 按占用状态向上归并，确认发布、读取和槽回收顺序。
4. 按区间顺序收束仍占用的层；跨核归并继续用原协议。
5. 与参考实现逐用例比对（覆盖非整除尾、单块、二的幂边界），并与顺序累加做同口径性能对比。

## 6. LLM 前置问题

块数有多少？单块上限由片上容量还是归约算法决定？是否要求固定累加顺序？片上能否容纳对数层缓存？非幂右半区与尾块如何折入主循环、主机侧与核内参数是否逐值等价？

## 7. 验收标准

数值与参考一致（求和类在阈值内，次序性差异已评估并有结论）；归约段周期与写回事务量下降；扫描二次幂前后、空输入与部分尾块，比较依赖等待、写回事务和总时间。总加法仍与块数同阶；精度或时间不达标时恢复原归约。

## 检索卡（短卡）

动作：按进位合并相邻等长区间的部分和，末尾收束剩余占用槽。
适用：长轴跨块归约受跨块累加依赖或中间写回限制。
限制：槽占用、读取和回收顺序须可证，浮点新次序须满足原合同。
范围：块间部分和归并，保留块内算法与跨核协议。
检索词：carry_layer_online_partial_merge、进位归并、部分和、依赖等待、写回事务。
机会：顺序更新同一累加器引起可测等待。
代价：需对数层对齐容量与末尾收束，块少时可能不划算。
