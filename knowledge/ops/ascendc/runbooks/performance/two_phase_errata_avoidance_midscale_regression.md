---
type: Runbook
title: 两阶段 errata 规避的代价：中间规模输给 ref 链
description: 为绕开 3002 的每行 V_S×MTE3 死锁而改用的两阶段行调度会二次读 h/r、串行化行相位并重复搬 weight，导致中间规模多行
  shape 的 kernel 时间高于 ref 多 aclnn 链；单行大 H 仍明显获胜。
tags:
- task.optimization
- topic.data_movement
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T06:12:54Z'
platforms:
- 310b
---

# 两阶段 errata 规避的代价：中间规模输给 ref 链

## 现象

18_FusedAddRmsnorm 在 310B 上用 `msprof --quick` 逐 case 采集（ref = 原生 PyTorch 多 aclnn kernel 链的整链 Task_Duration 求和，asc = 自定义 kernel），观测到：

- 中间规模、多行 fp32 形状：asc 的 kernel 时间**高于** ref 链（逐 case 表中该项 speedup 明显低于 1，是已采到的 8 例里最差的一类；10 例完整表未采集完，见失效边界）。
- 小 shape：两边都被 launch/同步开销主导，asc 略慢。
- 单行大 H 的 bf16 形状：asc 远低于 ref 链（ref 在小 batch 大 H 时反而退化）。
- 多行大 H 的 bf16/fp16 形状：asc 高于 ref。

同一批数字中，`[32,4096]` fp32 是两阶段调度代价最直观的样本；`[1,8192]`/`[1,5120]` bf16 是收益最大的样本。

## 适用场景

- 平台：310B（Ascend310B1 / DAV_3002 / dav-m300），CANN 8.5.1；msprof `--quick`（唯一性能脚本 `msprof_profile_run.sh`）。
- 对比双方：同一个 18_FusedAddRmsnorm 算子的两条实现路线——ref = 原生多 aclnn 链（整链 Task_Duration 求和），asc = 带两阶段 errata 规避的自定义 MemBase kernel。
- 粒度：kernel 级 Task_Duration；10 个 perf case。
- 路线优先级：`safety_fallback`（先保正确性；两阶段 + 每 block ≤4 行是当前的可靠路线）。
- 不适用：launch 开销主导的极小 shape（两边差异主要来自固定开销，不反映 kernel 效率）。

## 根因

两阶段行调度为绕开 [“每行 V_S 标量交接 × MTE3 存储”的死锁](../runtime/per_row_vs_mte3_deadlock_507014.md)，把每个 block 的处理拆成“全行归约”与“全行写出”两个相位：相位 1 只读 h/r 算 rstd 并写 UB 数组，相位 2 再次读 h/r、逐行搬 weight、缩放并写出。这带来四重代价——h/r 从 GM 读两次、行相位串行（MTE2→V 每相位等待，失去跨行流水）、每行重复搬运 weight、以及“每 block ≤4 行”抬高 block 数；因此在中间规模多行 shape 上，单 kernel 效率低于 ref 的满流水 aclnn 链。单行大 H 时行相位只有一次，且 ref 链在该形态下自身退化，所以仍明显获胜。

## 解决配方

本卡是 negative_result（代价记录），本会话没有落地的正向优化；当前实现即“两阶段 + 每 block 行数 ≤4”：

```cpp
// 相位 1：全行归约，rstd 写 UB 数组（无 MTE3 流量）
for (uint32_t row = 0; row < my_rows_; ++row) {
    LoadRow(row);
    ReduceRow();
    rstdArr.SetValue(row, rstd_);
}
// 相位 2：全行重读 + 缩放 + 写出（无事件对）
for (uint32_t row = 0; row < my_rows_; ++row) {
    LoadRow(row);                                    // 2nd GM read
    ScaleStoreRow(row, rstdArr.GetValue(row));
}
```

可行的优化方向（未在本会话实施、未验证）：消除每行 V_S 交接的归约写法以恢复单相位；把 weight 提到相位外只搬一次；按 H 分档放宽“每 block ≤4 行”（本会话只验证到 4 行安全、5 行可复现 hang，不能直接放宽）。

## 设计决策

- 正确性优先：先采用两阶段 + 行数上限把挂死消除，再讨论性能；性能回归如实记录为已知边界，而不是通过放宽精度/删用例来“达标”。
- 不因单轮 `--quick` 数字直接下最终结论：采集期间同机存在并行的 foreign msprof 任务，部分 case 的时间可能被争抢放大，需要干净复采再定论。

## 系统信息

- 平台：Ascend310B1（dav-m300 / DAV_3002），单设备 npu:0；CANN 8.5.1。
- 采集：`msprof_profile_run.sh --quick`（只做 1 轮，不采 aic-metrics）；ref/asc 各跑一遍，取 kernel Task_Duration。
- 运行时：torch 2.9.0+cpu / torch_npu 2.9.0。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 逐 case 表：中间规模多行 fp32 形状 asc 的 kernel Task_Duration 高于 ref 链（该项 speedup 明显低于 1）；单行大 H bf16 形状 asc 明显低于 ref；多行大 H 形状 asc 高于 ref。来源平台：310b；证据等级：tool_observed（相对同一算子的 ref/asc 两条路线）。
- 采集日志显示 `Quick mode: 1-round profiling (no aic-metrics)`、`Loaded 10 cases`。来源平台：310b；证据等级：tool_observed。
- 采集期间同机有 foreign msprof 任务并发（进程列表可见另一工作区的 `msprof_profile_run.sh --quick`）。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 未决项：10 个 case 的完整表与最终 geomean 在本 trace 内未被采集完（会话被 API 限额中断），只有 8 个 case 的逐行输出；geomean 数值来自后续协调消息，不作为本卡的工具观测证据。
- 部分 case 的绝对时间可能被并发 foreign 任务放大；同一算子的 asc/ref 相对比较可信，绝对数字不可跨批次比较。
- 未实施任何正向优化，因此“消除每行 V_S 后能恢复多少”未知；不能据此推断优化上限。
- 仅 310B + CANN 8.5.1；不同 CANN 版本 `ReduceSum` 内部事件可能不同。

## 坏实践

- 用单轮 `--quick` 且设备有并发任务时的数字直接作为最终性能结论。
- 引入两阶段/行数上限这类 correctness workaround 后，不回看中间规模与多行 shape 的回归。
- 把“geomean 达标”当作每个 case 都达标的证据（个别 case 可显著低于 1）。

## 误诊

- 初期以为 errata 规避只影响极端 shape；实测中间规模多行 shape 也出现明显回归，说明两阶段的串行/重复搬运代价是系统性的，不是个例。

