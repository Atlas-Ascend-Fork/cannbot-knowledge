---
title: SyncAll 全核栅障的参与约束与两个全败负边界：MIX 循环内与多核归并
summary: SyncAll 要求所有启动的核到达同一次栅障才能继续。参与方凑不齐（零任务核提前退出、blockDim 超物理核数、各核趟数不同、tiling 未设批调度）都会挂死；950 上另有两个全败负边界：taskRation 1:2 的 MIX 时间步循环内四种变体全挂，多核 reduce 归并四种同步方案全 507035。先核对参与约束，再决定是否引入 SyncAll。
use_when:
  - kernel 加 SyncAll 后 ST 无输出直到超时；注释全部 SyncAll 立即变成 507015
  - blockDim 超过物理核数，或各核循环趟数不同（尾块不均）时阶段边界处挂死
  - tiling 只调了 SetBlockDim，op_host 全文件搜不到 SetScheduleMode
  - 多核 reduce 写 workspace 部分和再 SyncAll 合并，流同步确定性报 507035
platforms: [950]
exec_model: []
scope: [kernel, cross-core, host]
tags: [domain/synchronization, domain/kernel-launch, symptom/hang, symptom/device-error, mechanism/deadlock, technique/bisect, api/SyncAll, api/SetScheduleMode, api/PipeBarrier, error/507035, error/507015]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/syncall_requires_batch_schedule_mode.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/mix_syncall_deadlock_pure_aiv_escape.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/507035_syncall_multicore_reduce.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ol_213_aicore_only_pipebarrier_not_syncall.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ol_226_whole_grid_syncall_blockdim_cap_equal_trip.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/s_mte3_event_mix_syncall_error.md
---

# SyncAll 全核栅障的参与约束与两个全败负边界：MIX 循环内与多核归并

## 适用条件

- kernel 侧用 `AscendC::SyncAll()` 做全核同步的多核算子：tiling 侧配 `SetScheduleMode` 的要求对所有用 SyncAll 的 kernel 成立，参与约束对整网格栅障成立。
- 正例（GDN head 切分、LightningIndexerGrad）与负例（GRU MIX、cross entropy loss 多核 reduce）都在 Ascend950 上验证，版本跨 CANN 9.0.0、9.1.0、9.1.T500、9.2.0；批调度约束的机制链来自检视条例与头文件，多流卡死本身未实测复现。
- 不覆盖 CrossCore flag 的身份空间与管道问题（见关联卡片）；不同 taskRation、不同平台上的 SyncAll 行为未验证。

## 要点

**先核对四条参与约束，再谈用不用。**

| 约束 | 违反后的表现 | 核对方法 |
| --- | --- | --- |
| 全员到场 | 零任务核提前 return 或跳过循环，其余核在栅障处等死 | 检查每条能到达 SyncAll 的路径，空工作核也要走到栅障 |
| 同批调度 | 多流场景各核被分开调度，全核集合凑不齐 | tiling 侧设 `SetScheduleMode(1)`；CANN 9.2.0 未导出常量，须自定义 `constexpr uint32_t BATCH_MODE_SCHEDULE = 1` |
| 同趟数 | 各核循环趟数不同，甲的第 N 次对上乙的第 N+1 次 | 每核循环次数取同一个 ceil 值，超界槽位只空转守卫计算、不跳过迭代与 SyncAll |
| 同批驻留 | blockDim 超物理核数，第二波未启动时第一波已到栅障 | host 侧 `blockDim = min(work_items, CORES)`，多余工作摊进 per-block 循环 |

**AiCore-only 的缺省选择是 PipeBarrier<PIPE_ALL>。** 各核数据独立时跨核栅障既无必要又有害：主计算循环内的 SyncAll 与零任务核可提前退出的路径上都禁止；只有全局初始化与收尾两个位置（所有核必须完成才开始或结束）允许。一处实测：AiCore-only kernel 把 9 处 SyncAll 换成 `PipeBarrier<PIPE_ALL>()` 后，B≥2 的多核挂死从 100% 变为 20/20 全过。

**两个全败负边界，结论加限定。** 其一：taskRation 1:2、按 batch 独立切分的 GRU MIX kernel，在时间步循环内做 Cube↔Vector 同步，加 SyncAll 挂死（600 秒超时）、去掉变 507015（AIV 读到未就绪的 Matmul 结果）、if/else 配平计数仍挂、照搬内置 LSTM 的 VECCALC 加 PipeBarrier 写法仍 507015（plog `mte error info: 0x3a24`），四条路线全部失败；已验证出路是纯 AIV 重写（Mul+ReduceSum 替代 Matmul）后 5/5 通过。其二：DAV_3510（28 AIC + 56 AIV）、CANN 9.1.0 上多核 reduce（workspace 部分和 + SyncAll + 主核归并）确定性 507035，硬件 SyncAll、软件 `SyncAll<true>(gm, ub, usedCores)`、只启有任务核、手写 GM 标志轮询四种方案逐一排除后仍复现，回退单核 reduce 后 105/105 ST 通过。两例都是特定形态下的反例记录，不能外推成"该平台 SyncAll 不可用"：同一平台上 GDN 的整网格 SyncAll（封顶核数、同趟数、空转守卫）与遵守批调度配对的用法实测可用。

**MIX 里的组合禁区。** KERNEL_TYPE_MIX_AIV_1_0 加硬 SyncAll 的多核归并里，S_MTE3、MTE2_S 跨流水事件确定性触发设备 507035（异步 sticky，可能在非预期 case 浮现）；聚合写到读的可见性用 `PipeBarrier<PIPE_ALL>` 实测已够。纯 AIV 或无线程级跨核归并场景下同一事件模式（group_norm 一类）实测可用，不能照搬进需要硬 SyncAll 的多核归约。

**判别动作。** 挂死时先做去 SyncAll 对照：去掉后变成 507015，说明参与方在凑但数据未就绪；去掉后恢复，说明栅障本身凑不齐。`grep -n "SetScheduleMode\|BATCH_MODE" op_host` 与 `grep -n "SyncAll" op_kernel` 不成对出现即风险态。多核 reduce 案例用跳段二分：跳过计算、保留"workspace 写 + SyncAll + 合并"仍 507035，跳过该路径不再崩（退化为纯精度错），即锁定同步路径。

## 验证与边界

- 实测（正例）：GDN（950PR，CANN 9.1.T500）blockDim=Nv≥32 挂死，封顶 min(Nv, CORES) 加同趟数空转守卫后解除；LightningIndexerGrad（950PR，CANN 9.0.0）9 处 SyncAll 换 PipeBarrier 后 20/20 稳定、26+ 配置全过。
- 实测（负例）：GRU MIX（950PR，CANN 9.2.0，taskRation 1:2）四变体全挂或全 507015；多核 reduce（DAV_3510，CANN 9.1.0）四方案全 507035，单核回退 105/105 ST 加 74/74 UT，同根因二次独立复现。两例机制层根因均未追到（reduce 案例未采 plog），结论限定在各自形态。
- 批调度约束：全部回归为单设备单流，修复前后均无卡死，"SyncAll + 默认调度模式 → 多流卡死"的机制链来自检视条例而非实测；`BATCH_MODE_SCHEDULE=1` 在 CANN 9.2.0 安装树内 grep 无定义，取值来自检视规则示例，升级版本须复核是否已由头文件导出。
- 未验证：CrossBlockSetFlag/CrossBlockWaitFlag 替代方案、不同 taskRation、S_MTE3 禁区在 MIX_AIV_1_0 之外的边界；内置 GRU/LSTM 在 MIX+SyncAll 下可工作，与本例的差异（usedCoreNum 来源、核数、二进制通道）未定位。

## 来源与关联

- 来源：syncall_requires_batch_schedule_mode.md（`ops/ascendc/runbooks/runtime/`），支持批调度配对约束与 SetScheduleMode 用法。
- 来源：mix_syncall_deadlock_pure_aiv_escape.md（`ops/ascendc/runbooks/compilation/`），支持 MIX 循环内全败记录与纯 AIV 出路。
- 来源：507035_syncall_multicore_reduce.md（`ops/ascendc/runbooks/runtime/`），支持多核归并全败记录、四方案排除与单核回退。
- 来源：ol_213_aicore_only_pipebarrier_not_syncall.md、ol_226_whole_grid_syncall_blockdim_cap_equal_trip.md（`ops/ascendc/optimizations/`），支持 PipeBarrier 缺省选择与封顶核数、同趟数配方。
- 来源：s_mte3_event_mix_syncall_error.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持 S_MTE3 与硬 SyncAll 的组合禁区。
- MIX 核角色与 SetBlockDim 传 AIC 数见 [MIX kernel 的 AIC/AIV 角色隔离](err-507046-mix-role-blockdim.md)；跨核 flag 的身份空间见 [跨核 flag 三类陷阱](cross-core-flag-pipe.md)；507035 的 plog 现场获取见 [507035 向量核异常排查](err-507035-plog-triage.md)。
