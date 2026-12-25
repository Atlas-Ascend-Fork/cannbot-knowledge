---
title: 核间层瓶颈判定：长尾、离散度、切核不足、头开销的阈值与反证
summary: 用 msprof 逐核耗时数据判多核负载问题：最慢核超过均值 1.25 倍判长尾（先排 NUMA 两簇偏斜）；不均衡度 (max−min)/max 超 30% 判严重失衡；block 行数不到物理核数三分之一判切核不足（最常见低垂果实，但短任务反证优先）；TaskDuration 减最慢核主体时间占比超 30% 判头开销，先减核。
use_when:
  - 单算子耗时与单核均值对不上，最慢核耗时超过全体均值 1.25 倍
  - profile 显示只用了几个 block，物理核大部分空闲
  - op_summary 里 Task_Duration 12us，最慢核主体时间只有 8us，差值占 33%
  - host 下发到 task start 的间隙有几十微秒且占总时长三成以上
platforms: [a2, a3, 950]
exec_model: []
scope: [host, cross-core]
tags: [domain/profiling, domain/tiling, symptom/perf-regression, mechanism/core-imbalance, mechanism/launch-overhead, technique/balance-tail, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/opstune/rules/l2_inter_core_bound_rules.md
---

# 核间层瓶颈判定：长尾、离散度、切核不足、头开销的阈值与反证

## 适用条件

- 已有 msprof 逐核耗时数据后判断多核负载分布问题：长尾、离散度、切核不足、头开销、host 下发阻塞五个方向的判定条件、反证与机制方向。阈值全部来自一线调优实践标定（a2、a3、950）。
- host 下发阻塞档是集群场景专用、规划态初值（未在真实集群实战标定）；判定输入为各核执行耗时（time mean/max/min）、逐核数据行数（即 block 数）、物理核数与 Task Duration。
- 不覆盖纯通信类算子的核间等待；单核 pipe 层判定另见关联卡，两层判定并行使用。

## 要点

**读数口径。** block 行数取自逐核数据行数；aic_ 开头的列整列为 NA（未用 Cube 核）时，行数按有效行计。

**阈值表。**

| 信号 | 判定条件 | 含义与方向 |
| --- | --- | --- |
| 长尾 | time_max > time_mean × 1.25 | 最慢核拖住整体（木桶），做尾块均衡或重切 |
| 离散度警告 | (max−min)/max 在 10% 到 30% | 负载有漂移，收益有限 |
| 离散度严重 | (max−min)/max >30% | 负载明显不均，收益空间大 |
| 切核不足 | block 行数大于 0 且小于物理核数 × 33% | Block Dim 不足是最常见的低垂果实 |
| 头开销 | TaskDuration 减最慢核主体时间占比 >30% | 数据量太小或核数太多，先减核再谈其它优化 |
| host 下发阻塞 | 下发间隙 >50us 且占 task_duration >30% | 集群视角的 host 侧证据，规划态档 |

**长尾先排 NUMA。** 前后半段核的均值差距达到 2% 以上时，提示 NUMA 或 L2 slice 负载偏斜，按蛇形行窗口（block swat）分派或尾轮均衡处置，优先于普通的增核重切。

**切核不足必须过短任务反证。** Task 耗时小于 25us 时增核可能放大头开销：A2 满核头开销约 20 到 21us。数据量小时少核等于少头开销，增核前先权衡。这条反证是切核类优化最常见的失效原因。

**host 下发阻塞主导时算子侧收益有限。** launch 到 task start 的 host 间隙主导时，先解 host 下发：流组织、launch 合并、降低 host 占用；此时在 kernel 侧继续投入收益有限。该档阈值是初值占位，实战标定后再依赖。

**收益预期（实践标定值，待独立复测）。** 长尾处置 1.05 到 1.3 倍；离散度警告档 1.0 到 1.1 倍、严重档 1.1 到 1.5 倍；切核不足 1.2 到 3.0 倍（一个 4 核改 20 核的案例实测 4.75 倍，区间取保守下界）；头开销治理 1.05 到 1.2 倍。

**机制方向路由。** 长尾与切核类命中走 tiling 侧：尾块均衡、蛇形行窗口、提高 Block Dim；头开销命中走实现侧：减核、缩小 TilingData、TPipe 外置。

## 验证与边界

- 全部阈值来自一线调优实践标定，属实践口径；host 下发阻塞档为初值占位，未在真实集群场景标定，先按方向参考。
- 收益倍数除 4 核改 20 核的 4.75 倍为单案例实测外，其余区间是实践预估，未独立复测；单算子的实际收益以成对测量为准。
- 长尾判定的 1.25 倍与离散度分档在核数很少时统计意义弱，判前确认数据覆盖全部参与核。
- 头开销的"最慢核主体时间"按木桶口径取最慢核，减核后再复测头开销占比确认收敛。

## 来源与关联

- 来源：l2_inter_core_bound_rules.md（`ops/ascendc/optimizations/opstune/rules/`），支持全部判定条件、反证、收益预期与机制路由。
- 单核 pipe 层的 bound 判定与 MTE 真假 bound 见 [单核层瓶颈判定：pipe 占比阈值与 MTE 搬运的真假 bound](single-core-bound-classification.md)。
- 让所有核有活干、余数均衡的做法见 [分核先核对发射核数：删人为行数下限、次轴补切、余数摊匀、核数按工作量收敛](../tiling-and-dispatch/activate-all-cores-partitioning.md)。
- 启动与初始化固定开销的构成见 [启动到首搬的头开销：先拆硬件段与软件段，再把首次搬运前移进初始化](../pipeline/launch-init-overhead.md)。
