---
title: 批量 launch 随机 507015：事件握手不覆盖 MTE2 落 L1 与 Cube 读 L0 的窗口
summary: 手写 Mmad 流水单跑正常、成批下发时间歇崩溃：事件握手只约束指令发射顺序，管不到 MTE2 页搬运落进 L1 的窗口和 Cube 读 L0A/L0B 操作数的窗口；在 L1 到 L0 搬运前插全屏障实测有效，代价是等待在途页搬运。
use_when:
  - EE9999: ... error code 507015 (aicore exception)，同一二进制单跑不现、成批跑必现
  - plog 解码出 L0B read/write conflict in the MTE (same address)，errcode 0x8000004000
  - 大 shape 0 到 2 次迭代内必现，小 shape 40 次不现，出错 blk 各核随机
  - 换事件 id、Mmad 后加 PipeBarrier<PIPE_M> 或换 PIPE_MTE2 屏障都无效
platforms: [a2]
exec_model: [cube]
scope: [kernel]
tags: [domain/compute-cube, domain/synchronization, symptom/device-error, symptom/nondeterministic, mechanism/event-counting, mechanism/pipe-dependency, api/SetFlag, api/WaitFlag, api/PipeBarrier, tool/plog, error/507015]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/failure_patterns/f4_l0a_l0b_event_window_conflict.md
---

# 批量 launch 随机 507015：事件握手不覆盖 MTE2 落 L1 与 Cube 读 L0 的窗口

## 适用条件

- 手写 gemm/Mmad 流水（L1 到 L0 搬运加 Mmad）在批量或连续 launch 场景随机崩溃，单次 accuracy 执行不现。已确认环境：CANN 9.1.0、Ascend910B2C、bisheng，attention 与 matmul 类算子在同一 build 上复现。
- 不覆盖跨 launch 的 L0B 竞态（那次故障单跑也可能复现，见关联卡片），也不覆盖单跑即报的确定性故障。

## 要点

**报错形态。** `EE9999 ... error code 507015 (aicore exception)`，plog 解码为 `L0B read/write conflict in the MTE (same address)`（errcode 0x8000004000）或 `L0A read/write conflict`（errcode 0x4000000800）；`mte error info` 与 `fixp_error0` 低位相同；出错 `blk` 随机（观测到 2/3/8/9/14/23，blockDim=24）。大 shape 在 0 到 2 次迭代内必现，小 shape 40 次不现。单跑通过加批跑随机是这类窗口竞态的典型签名。

**根因。** `SetFlag/WaitFlag<HardEvent::MTE1_M>`、`<M_MTE1>` 与 per-ring-slot 的 `<MTE2_MTE1>`（配合 L1_DRAIN=false 关掉 gemm 入口整条 MTE2 排空）只覆盖指令流的发射顺序，不覆盖两段硬件窗口：MTE2 page DMA 真正落进 L1 的窗口（MTE1 随即读该页），以及 Cube 对 L0A/L0B 的操作数读窗口。下一步的 L1 到 L0 store 写进“MTE2 正在填的 L1 页”或“Mmad 正在读的 L0 地址”，MTE 检测到同地址读写即抛错并中止整个 launch。

**排除过的方向。** 换事件 id 隔离两个方向（MTE1_M 移到 id 2/3）无效，不是 id 复用问题；只在 Mmad 之后加排水（PipeBarrier<PIPE_M> 或 PIPE_ALL）无效，排的是指令流，不是 Cube 的读窗口；把 PipeBarrier<PIPE_ALL> 换成 PipeBarrier<PIPE_MTE2>() 无效。槽位复用距离 2（L0 双槽跨调用交替）且完全去掉 drain 时仍崩：Cube 对 L0A/L0B 的操作数读可以落后 M 流水超过 1 个 Mmad，事件与 2 步复用距离都不够。

**实测有效的修复。** 在 `WaitFlag<M_MTE1>(pp)` 之后、copy_l1_to_l0a/b 之前插入 `PipeBarrier<PIPE_ALL>()`：修复后单 case 60/60、混合 bundle 60/60、连续 3 次全量 50 例 batch 无 507015。代价是该屏障会等待刚发出的 page DMA，实测 geomean 480.55us 到 716.6us（约 1.49 倍劣化）。已验证的回血一步：把下一组的 page DMA 发射点移到本组 gemm 之后（实测 781.5 到 716.6us）；PV 相位、per-slot 与 fp32 路径的预取块后移是同一方向。

**归因。** 批量场景先确认错误与候选改动无关：用未改动的种子二进制在同一环境复现同一错误，再进入修复；修复有效性的口径是重复迭代加连续全量 batch，单次通过不算数。

## 验证与边界

- 修复有效性在 910B2C、CANN 9.1.0 上经三组实测：单 case 60 迭代、混合 bundle 60 迭代、连续 3 次全量 50 例 batch，零 507015；性能代价为同设备实测。
- “Cube 操作数读可落后超过 1 个 Mmad”来自槽位复用距离 2 且去 drain 的对照实验，只给出下界，没有精确的硬件窗口长度。
- 事件握手不覆盖 DMA 窗口的结论绑定该 build；换 CANN 版本或平台后，先重跑批量探针确认行为再套用。
- 哪些事件组合足以覆盖窗口没有系统结论；per-slot 事件加 L1_DRAIN=false 本身就是已确认的失败组合。

## 来源与关联

- 来源：f4_l0a_l0b_event_window_conflict.md（`contrib/ascendc/optimizations/evolution_strategies/failure_patterns/`），支持报错形态、根因、无效方向清单与修复数据。
- 跨 launch 的同类竞态与“单跑通过不算数”的评测纪律见 [跨 launch L0B 竞态](err-507015-l0b-launch-race.md)。
- 507015 与 507035 的 plog 排查入口见 [507035 向量核异常排查](err-507035-plog-triage.md)。
- 事件按计数消费的配平规则见 [SetFlag/WaitFlag 逐轮配平](err-507014-setflag-waitflag-pair.md)。
