---
title: 910B2C 同 launch 内 GM 写后读不可靠：分阶段 launch 用 stream 顺序当同步
summary: 910B2C 上两类跨相位同步都不可靠：一次下发里 MTE3 写 GM 后由 MTE2 读回会拿到旧数据或丢写；跨核 flag 的信用跨次残留，多次调用里从第二次起错乱。出路相同：按相位拆成多个 entry 在同一 stream 上顺序下发，相位间不插跨核硬件信号。
use_when:
  - 每个 case 都报 npuSynchronize error 的 2-launch 纯设备方案，同一次下发里先写后读
  - 单次调用完全正常，同进程第二次调用起错乱，代码里有 CrossCoreSetFlag
  - 想给多相位纯 AIV 算子的 GM 中间量找可靠的跨相位可见性
platforms: [a2]
exec_model: []
scope: [kernel, cross-core, host]
tags: [domain/kernel-launch, domain/synchronization, symptom/crash, symptom/wrong-result, symptom/nondeterministic, mechanism/pipe-dependency, mechanism/event-counting, technique/probe, api/EXEC_KERNEL_CMD, api/CrossCoreSetFlag, error/107000]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p145_multilaunch_no_same_launch_gm_rw.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p163_attention_staged_launch_cv.md
---

# 910B2C 同 launch 内 GM 写后读不可靠：分阶段 launch 用 stream 顺序当同步

## 适用条件

- 多相位算子（中间量经 GM workspace 传递）在 Ascend910B2C（a2）上的两类故障：同一次下发内 MTE3 写 GM 后读回不可靠；跨核 flag 流水的信用跨次调用残留。来源未标注 CANN 版本。
- 分阶段方案对纯 AIV 多相位与 AIC/AIV 混合相位都适用；不覆盖 UB 容量规划与单相位内的流水同步。

## 要点

**两种不可靠，一张表分清。**

| 写法 | 现象 | 判别 |
| --- | --- | --- |
| 同一次下发内写 workspace 再读回 | 读到中间值或丢写，报 npuSynchronize error 或数值错乱；实测 2-launch 纯设备方案在每个 case 都崩 | 单 case 即现，与调用次数无关 |
| CrossCoreSetFlag/CrossCoreWaitFlag 做单核内 AIC/AIV 流水 | flag 信用跨次残留，同进程里第二次调用起错乱，单次可能完全正常 | 先看多次连续调用是否确定，不要先怀疑数值 |

910B2C 上 MTE3 到 MTE2 方向的事件计数有限（15 次），DataSyncBarrier/PipeBarrier 无法可靠替代下发边界。可靠的跨相位可见性由 stream 顺序保证：两次下发之间 stream 隐含 barrier。

**分阶段下发结构。** 每个相位一个独立 entry，host 在同一 stream 上顺序下发，相位之间不使用任何跨核硬件信号：

```cpp
EXEC_KERNEL_CMD(kernel, nCore, xPad, out, /* ... */ mode0);   // 相位 0
c10_npu::getCurrentNPUStream().synchronize();
EXEC_KERNEL_CMD(kernel, nCore, /* ... */ mode1);              // 相位 1
// 后续相位同构
```

AIC/AIV 混合的 attention 分法（同一原则）：qk（AIC，Mmad 输出 fp32 到 wsS）、soft（AIV，整行 softmax，P 按输入 dtype 量化写 wsP）、pv（AIC，L0C fp32 累加后按用户 layout 直接 strided 写回）、out（AIV，cast 与布局重排）。代价是 S 与 P 各过一趟 GM workspace，收益是去掉跨核 flag 的竞态与空转，QK 与 PV 拿到 Cube 吞吐。实测 54_OptimizedFlashAttention：融合版 9510us，分阶段 1847us（5.15 倍），继续优化后 1589us，精度 50/50 global MERE。

**entry 组织。** 每个 entry 一个翻译单元、一个 binary；多个 MIX entry 塞进一个 binary 会注册失败（107000），必须拆库。下发数固定后，host 侧的 tiling 与 workspace 可按 shape 缓存。

**下发数的取舍。** 并非越少越好也不是越多越好：每个下发是否有独立可并行工作决定去留；相位间数据量小且 host 能算完的，合并或挪到 host 计算的收益更大。H×W 极小（如 7x11）的小图场景不要机械套多下发。

**分阶段不豁免 kernel 内部的跨引擎顺序。** MTE3 写 P 后立刻 MTE2 读回、V 写与 MTE3 读共用 buffer，仍要插 V_MTE3 或 PIPE_ALL，不能只靠 V 内部顺序。UB 压到临界（约 195KB）会出现间歇性 MPU 违规或写丢失，表现为某些 case 偶发失败、重跑又过；预算收到约 150KB 后消失。mask 语义上，全 masked 行的 max 用 fp32 lowest（-3.4028e38），写成 -1e38 会在近零输出上出现结构性误差超限。

## 验证与边界

- 同 launch GM 写后读不可靠：910B2C 实测，2-launch 纯设备方案每个 case 都报 npuSynchronize error；改分段后 50/50 精度、geomean 1.28x（其中一段挪 host 计算）。
- flag 信用跨次残留与分阶段收益：同设备背对背 A/B（融合 vs 分阶段）实测，54_OptimizedFlashAttention 50/50（49/50 有效）；来源未标注 CANN 版本，换版本先复验 flag 行为。
- S 物化流量是分阶段结构的硬下限：kv 很大时 S 与 P 各过一趟 GM，单次调用可达数百 MB，调参解决不了；小 M decode 场景下发固定开销压倒计算量，另有纯 AIV 路线。
- 事件计数上限“15 次”为该平台实测口径，未列官方文档出处。

## 来源与关联

- 来源：p145_multilaunch_no_same_launch_gm_rw.md（`contrib/ascendc/optimizations/evolution_strategies/cards/`），支持同 launch GM 写后读不可靠的结论、事件计数上限与分段结构。
- 来源：p163_attention_staged_launch_cv.md（同目录），支持 flag 信用残留、四段 entry 分法与陷阱清单。
- 单次通过不代表无竞态的评测纪律见 [跨 launch L0B 竞态](err-507015-l0b-launch-race.md)。
- 失败集合漂移的判别见 [同一 kernel 两次运行结果不同](nondeterminism-four-hazards.md)。
