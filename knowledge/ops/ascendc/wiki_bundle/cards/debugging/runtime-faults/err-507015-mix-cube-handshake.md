---
title: MIX 多阶段 kernel：pipe Reset 清全局事件池，Cube 栏栅自包含配对，跨核握手用托管抽象
summary: 多阶段 MIX kernel 在阶段间调 pipe Reset 会释放全局事件池，跨 Reset 持有的持久事件信用或硬编码事件 id 都会与回收 id 撞车，表现为静默挂死或 507015。Cube 内部栏栅改为单次 Run 内自包含的 FetchEventID Set+Wait；AIC↔AIV 结果握手优先用托管抽象，手写要同时拿对模式、flag、管道、id 与 GM 可见性。
use_when:
  - kernel 里搜到 pipe_->Reset()，Cube 段的搬运或 Mmad 之后不再返回，rc=124 超时被杀
  - 栏栅写成 EVENT_ID0 这类字面量，与周围托管的 id 撞车，设备报 507015
  - 结果统计量在 0 与 64 之间漂移或偶发 507015，而模式、flag、管道、id 都已显式写出
platforms: [950]
exec_model: [cube]
scope: [kernel, cross-core]
tags: [domain/synchronization, domain/compute-cube, symptom/hang, symptom/device-error, mechanism/deadlock, mechanism/pipe-dependency, api/FetchEventID, api/SetCrossCore, api/WaitCrossCore, error/507015]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ol_223_reset_safe_fetcheventid_l0_fences.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ol_206_prefer_managed_cross_core_handshake_abstraction.md
---

# MIX 多阶段 kernel：pipe Reset 清全局事件池，Cube 栏栅自包含配对，跨核握手用托管抽象

## 适用条件

- 多阶段 MIX kernel（AIC+AIV、用户手写 Cube），阶段之间调用 `pipe_->Reset()`；或需要在 MIX 里做 Cube↔Vector 结果握手并选择同步写法。
- 两条记录都在 Ascend950 上验证：Reset-safe 栏栅在 950PR_957b、CANN 9.1.T500（GDN chunk_gated_delta_rule）；托管抽象对照在 CANN 9.0.0（FA graybox）。
- 910_V220 上即使用 FetchEventID 分配的核内栏栅也仍挂死，该形态在此讨论范围之外。事件池的容量数字与按池计数方法见关联卡片。

## 要点

**Reset 之后不能跨边界持有任何同步状态。** Reset 释放的是全局事件池，不是某个队列；Init 里预置的 Buffer<> 持久信用（先 SetFlag 一次、后续各轮 Wait 消费）在 Reset 后与回收的 id 撞车。判定规则：每个 Run 在 AIC 内自包含（GM→L1→L0A/B→Mmad→Fixpipe→GM 一次走完）就用动态自包含栏栅，丢弃双缓冲只损失调用内的流水重叠（性能），不损失正确性；Buffer<> 信用模型只在 Init 对 kernel 生命周期只调一次时成立（如库 MatmulImpl 在阶段循环之前 Init）。绝不硬编码 EVENT_ID0..N 字面量，它们会与周围代码托管的 id 撞出 507015。跨核的 workspace-GM 握手与核内栏栅分开，不共用 flag id。

**自包含栏栅的最小形态。** id 从（Reset 后的）全局池动态取，Set 与 Wait 背靠背，调用结束不留信用：

```cpp
template <HardEvent EVT>
__aicore__ inline void RbSetWaitFlag() {
    event_t e = GetTPipePtr()->FetchEventID(EVT);
    SetFlag<EVT>(e);
    WaitFlag<EVT>(e);
}
// GM->L1 后 RbSetWaitFlag<MTE2_MTE1>()；LoadData 到 L0A/B 后 MTE1_M；
// Mmad 后 M_FIX；Fixpipe 后 FIX_MTE2
```

**手写 AIC↔AIV 结果握手要同时拿对五个维度。** 同步模式、每个消费者 AIV 一个 flag（1 AIC→2 AIV 时第二个消费者用 id+16，单一 flag 会让第二个 AIV 竞速）、非对称管道（生产者 Set 用完成侧流水如 PIPE_FIX，消费者 Wait 用消费侧流水如 PIPE_V）、托管的不冲突 id，以及 GM 路由结果的显式可见性排序：消费侧首触是 MTE2 读 GM 时，只靠 flag 管道序仍会竞速，实测表现为统计量在 0 与 64 之间漂移、507015 aivec 越界，需要结果改经 UB 或加显式 GM 可见性栅。逐个补维度会一处处暴露下一处：对称模式死锁 → 改模式加双 flag → 结果 nan（另一处广播缺陷）→ 换 Wait 管道编译通过但 GM 路由仍竞速 → 处理 GM 可见性。

**优先托管抽象。** `Buffer<SyncType=CROSS_CORE_SYNC_FORWARD>` 配 `.SetCrossCore()`/`.WaitCrossCore()` 封装了管道选择、id 管理、路由与栅栏，记录中首次构建即逐位一致且无死锁。手写只在有具体理由时使用，并预期走完全部子情形。

**模式取值的两条记录有张力。** 一条（950PR，CANN 9.1.0，单消费者握手）实测 `CrossCoreSetFlag<2, ...>` 5/5 逐位一致，官方文档也写明 mode 2 即同一 AI Core 内 AIC↔AIV；另一条（FA graybox，CANN 9.0.0，1 AIC→2 AIV 软件流水结果交接）实测对称 mode 2 死锁，改 mode 4 加每消费者双 flag 后通过。模式没有安全默认：按同架构已交付算子取值，并在自己的消费者拓扑上实测。

## 验证与边界

- 实测（950PR_957b，CANN 9.1.T500）：Reset-bearing 多阶段 MIX Cube 改用自包含栏栅后通过；V220 上同类改动仍挂死，未解决，不外推。
- 实测（FA graybox，CANN 9.0.0）：五轮迭代逐级闭合子情形；整条走托管抽象的参照实现首次构建 64/64 逐位一致。
- mode 2 与 mode 4 的张力按各自消费者拓扑写明成立条件，两者之间未做单一变量对照；升级 CANN 后先复核模式语义再复用结论。
- 池容量（每池 8 个）与 Reset 生命周期是两个独立失败面，叠加出现在 Reset 多阶段加多 Buffer 的 kernel 里时要分别核对。

## 来源与关联

- 来源：ol_223_reset_safe_fetcheventid_l0_fences.md（`ops/ascendc/optimizations/`），支持 Reset 语义、自包含栏栅与硬编码 id 的 507015 陷阱。
- 来源：ol_206_prefer_managed_cross_core_handshake_abstraction.md（`ops/ascendc/optimizations/`），支持手写握手的五个维度、托管抽象与模式张力记录。
- 池容量与静默挂死的计数方法见 [事件 id 池只有 8 个](event-id-pool-exhaustion-hang.md)；flag 身份空间、撞号与 WaitFlag 默认管道见 [跨核 flag 三类陷阱](cross-core-flag-pipe.md)；507015 的另一形态（事件握手不覆盖 DMA 窗口）见 [批量 launch 随机 507015](err-507015-l0ab-event-conflict.md)。
