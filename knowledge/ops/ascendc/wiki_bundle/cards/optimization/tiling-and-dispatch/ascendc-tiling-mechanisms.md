---
title: 多核 tiling 调优机制表：切核不足、长尾、搬运次数多、MN 欠并行各走哪条
summary: kernel 慢在多核侧时按场景选机制：切核不足先提 Block Dim（有 4 核到 20 核、核利用率 10% 到 50% 的案例），但单任务小于 25us 时增核放大头开销；总量不整除核数走尾块均衡；长尾持续用蛇形行窗口加尾块合并加末轮再切分；mte2 指令数过大先增大 tile；M、N 切不满核而 K 长则切 K 到空闲核。多机制冲突先做卡间、核间、单核 Buffer 三层联动建模再单变量实测。
use_when:
  - profiling 显示 Block Num 远低于物理核数，或多核间耗时长尾、前后半段核均值差明显
  - mte2_instructions 偏大、MTE2 搬运次数多，想放大 tile 又怕超容量
  - matmul 族算子总块数低于 AIC 核数而 K 轴很长，单核串行段拖慢整体
  - 同时想动 baseM、核数与 Buffer 规划，不知道先动哪个
platforms: [950, a2, a3]
exec_model: []
scope: [host, cross-core]
tags: [domain/tiling, domain/profiling, mechanism/core-imbalance, technique/balance-tail, technique/ab-compare]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/opstune/mechanisms/ascendc_tiling.md
---

# 多核 tiling 调优机制表：切核不足、长尾、搬运次数多、MN 欠并行各走哪条

## 适用条件

- 端到端或单 kernel 性能不足，且已确认瓶颈落在多核切分与负载侧（切核不足、核间长尾、负载不均、搬运次数多、M/N 欠并行）的算子。机制表覆盖 a2、a3、950；其中 Block Dim 提升的量化数字（4 核到 20 核、核利用率 10% 到 50%）来自单案例实测，其余条目为机制归纳。
- 单核层瓶颈（流水占比、带宽口径）的判定不在这张卡的范围，先读测量与瓶颈判定类的卡再回到这里。

## 要点

**按场景选机制。**

| 场景 | 判别信号 | 机制 |
| --- | --- | --- |
| 切核不足 | Block Num 或占用率远低于物理核数 | 提升 Block Dim，最低垂的收益；单任务小于 25us 时增核放大头开销，以 Task Duration 为权衡判据 |
| 核间长尾 | 数据总量不整除核数，尾核拖尾 | 尾块均衡：尾块分散到更多核 |
| 长尾持续 | 前后半段核均值差 2% 以上，提示 NUMA 或 L2 slice 偏斜 | 蛇形行窗口 + 尾块合并 + 末轮二维再切分 |
| 搬运次数多 | mte2_instructions 偏大 | 增大 tile（与 UB 预算联动，先核容量再动） |
| M/N 欠并行 | 总块数低于核数且 K 长 | streamk（SK 或 DP+SK）：切 K 到空闲核，AIV 归约，matmul 族适用 |
| 尾碎片不均 | M/N 并行度够（核数的数倍以上）但尾碎片负载不均 | 同蛇形行窗口一族的尾碎片处理 |

**三层联动建模放在改参数之前。** 卡间切分、核间切分、单核 Buffer 规划跨层耦合：改一个 baseM 会同时改变通信粒度、核利用率与 L1/L0 容量。多个机制候选冲突时，先做 tiling 建模，输出卡间切分、多核切分（Cube 侧 L1+L0 split、Vec 侧 UB split）、Buffer 规划与分支场景覆盖，再挑单变量进实测；建模是决策工具，收益以单变量实测为准。

**改完怎么验证。** 切分改动后同口径复跑：占用率与不均衡指标的位移是机制生效的证据。tile 增大前先做 L1/L0/UB 三级预算核算，容量超限会直接 device fault。streamk 与蛇形行窗口一族构成互斥判定树，按算子族选型，不叠加使用。

## 验证与边界

- 机制表与三层建模为归纳性知识，覆盖 a2、a3、950；Block Dim 提升的量化数字（4 核到 20 核、10% 到 50%）是单案例观测，换算子重新测。
- 单任务小于 25us 谨慎增核是经验阈值，来源未给跨平台常量与推导。
- mte2_instructions 与 tile 尺寸的联动受 UB 预算约束；尾块与余数的具体摊匀算式见关联卡片。

## 来源与关联

- 来源：ascendc_tiling.md（`ops/ascendc/optimizations/opstune/mechanisms/`），支持机制表、三层建模顺序与验证回滚口径。
- 让所有核有活干、余数摊匀与数据倾斜的具体配方见 [分核先核对发射核数](activate-all-cores-partitioning.md)。
- 纯向量 kernel 的 AIV 占用与 MIX 声明见 [纯向量 kernel 声明 AIV_ONLY](kernel-ratio-aiv-utilization.md)。
- 核间层瓶颈的判定规则语义见 [核间层瓶颈判定](../profiling/multi-core-bound-classification.md)。
