---
title: 广播选型先试 OneDim，再按切分轴选择 NDDMA 或连续搬运
summary: 合轴后每个输入都是满形状或纯标量时，可先考虑一维路径。多维广播还需区分广播轴是否落入当前分块，避免把需要重复读取的元素当作连续数据。
use_when:
  - Broadcast 合轴后还有部分输入需要按行重复读取
  - Add 两个输入分别是 [M,1] 和 [1,N]，偶发 NaN
  - 广播轴 stride 为零，切分后尾块不对齐
platforms: [950]
exec_model: []
scope: [host, kernel]
tags: [domain/tiling, symptom/perf-regression, mechanism/dma-stride, technique/probe]
status: stable
sources:
  - workbench@921c35da7028fe434b68eba1b4c360b1721ecab2:modules/skills/query/asc-harness-query-find-optimization-patterns/references/broadcast/broadcast_design.md
---

# 广播选型先试 OneDim，再按切分轴选择 NDDMA 或连续搬运

## 适用条件

适用于 Ascend 950 的 DAV_3510 广播计算。某个输入在部分轴长度为一或源步长为零，需要展开到输出形状。先确认合轴后的形状和分块范围，再决定搬运方式。

## 要点

从随包 Wiki 的 `optimization/references/broadcast/broadcast_design.md` 进入。对每个输入分别标注广播轴、连续轴和切分轴，按实际源偏移判断能否复用相同数据。只看输出元素总数无法确定哪一条路径可用。

- 合轴后如果每个输入都是完整形状或纯标量，先查 onedim_design.md。完整输入直接搬运，标量在首块填充后复用，分块退化为一维。对于两个输入分别为 [M,1] 和 [1,N] 且两维都大于一的情况，两者都是部分广播，不能按纯标量处理。
- 切分轴自身需要广播时，查 nddma_design.md，核对多维搬运中源步长为零的轴、数据类型和尾轴对齐要求。搬入过程中展开时还要按展开后的大小核对片上空间。
- 广播轴全部在切分轴外侧且切分轴连续时，查 datacopypad_design.md。外层偏移计算保持广播轴的源步长为零，每轮搬一段连续数据。大形状或非对齐尾块继续查 advanced_tiling.md，分别计算有效长度与填充范围。

## 验证与边界

使用标量、同形状、部分轴广播及非对齐尾块逐一核对源偏移和结果。出现 NaN 时先确认实际分支与尾块访问范围。接口类型和对齐限制按目标 SDK 核对，性能结论需同条件复测。

## 来源与关联

- broadcast_design.md 给出优先级、轴位置与搬运路径的对应关系。
- 参见[融合计算单元拆分](operator-family-routing.md)。
