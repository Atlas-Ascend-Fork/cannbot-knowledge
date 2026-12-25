---
title: SetFlag/WaitFlag 按轮配平：缺一次回填或多 set 单 wait 都会在第二轮悬挂或错值
summary: 事件按计数消费，每个 WaitFlag 消耗一次 SetFlag。多轮结构里某一轮只消耗不回填，chunk≥2 或循环第二轮起等不到事件，aicore timeout 507014；同 ID 重复 set 只配一个 wait 则搬运失去逐份定序，静默错值或 EE9999 挂死。修复是把等待与回填写成对称账目，逐轮配对。
use_when:
  - chunk=1 用例全过、chunk=2 首量子挂死，日志报 RTS_HWTS: Aicore timeout，error code is 507014
  - 循环份数 ND=1 正常、ND=2 起随机挂死或整批错值；展开后同通道多次 SetFlag、循环外只有一次 WaitFlag
  - 条件 epilogue 某分支不产生数据（空核、return 提前退出），对端却固定 Wait
  - 审计同步只核对 Set 与 Wait 的静态个数相等就放行
platforms: [310p]
exec_model: []
scope: [kernel]
tags: [domain/synchronization, symptom/hang, symptom/wrong-result, mechanism/event-counting, mechanism/deadlock, api/SetFlag, api/WaitFlag, error/507014, error/EE9999]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/event_counting_debt_across_chunks_deadlock.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/ee9999_token_set_wait_unpaired_mte1.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/synchronization/conditional_consumers_and_empty_publication.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/synchronization/tiled_pipeline_event_lifecycle.md
---

# SetFlag/WaitFlag 按轮配平：缺一次回填或多 set 单 wait 都会在第二轮悬挂或错值

## 适用条件

- 两趟（统计+写出）、多 chunk 切分或循环份数 ≥2 的 kernel：同一事件通道在一轮 kernel 里要走多遍，事件账目在这类结构上出问题。
- 两个判别案例都在 Ascend310P3（dav-m200）与 CANN 9.1.0 上实测：一个变长 softmax 反传（chunk≥2 挂死 507014），一个 FlashAttention 反传（ND≥2 静默错值或 EE9999 挂死）。计数语义与配对纪律来自 SetFlag/WaitFlag 官方文档和同步审计 guide，其他平台按机制推断。
- 不覆盖跨核 flag 的身份空间与管道问题（见关联卡片）；chunk 恒为 1、循环只走一遍或每轮重建缓冲的实现触发不了欠账路径。

## 要点

**判别一：欠账（缺回填）。** chunk=1 全过、chunk≥2 首量子挂死并报 `RTS_HWTS: Aicore timeout` 与 507014，是事件账目跨轮不闭合的典型形态。机制：某轮的量子 Wait 消耗了上一轮留下的事件，末尾只回填自己的方向，每量子净欠一账；欠账在下一个等该事件的量子处兑现成悬挂。修复是在消耗发生的同一轮末尾、用与等待相同的守卫把事件补回去：

```cpp
SetFlag<HardEvent::V_MTE2>(evE);
if (mte3Armed) {
    // 本量子消耗了 C/D，必须回填，否则下一 chunk 首量子 Wait 悬挂
    SetFlag<HardEvent::MTE3_MTE2>(evC);
    SetFlag<HardEvent::MTE3_V>(evD);
}
```

等待与回填必须用同一个守卫变量：只给等待加守卫、不给回填加，账目照样欠；守卫置真时机提前会让悬挂点前移。不能删掉等待（它保护上一轮 MTE3 读完输出缓冲），也不能把事件改成一次性 arm，计数的节奏就是每轮一次。

**判别二：聚合配对（多 set 单 wait）。** 循环份数 ND≥2 时随机挂死（`EE9999: rtDeviceSynchronizeWithTimeout execution failed, reason=aicpu exception`）或静默错值（slot 行峰值混杂、bad=64/64），ND=1 正常。同 ID 重复 SetFlag 不构成可累计的令牌余额：循环内每轮 set、循环外一次 wait，没有为每份数据建立一一对应的等待，搬运失去逐份定序。合法写法只有两类：同实例内一 set 一 wait 紧邻配对，或 wait 承接前序实例的 set 作流水线式消费，全程收支平衡。

**对账方法。** 把循环展开后逐通道画 set/wait 配对表：每次 set 恰被一个顺序在其后的 wait 消费、收支平衡；不能只数整个函数里 Set 与 Wait 的静态个数。Set 数等于 Wait 数既不排除条件分支里的漏配，也不排除任意时刻的积压溢出。Wait 在源码里出现得更早未必错，可能承接上一轮或对端的发布；同一执行链在无初始通知时先 Wait 后 Set 才有死等风险。

**条件消费者与空分支。** 固定等待某一个流水的实现覆盖不了另一个分支的首消费者：epilogue 在 EnableRelu=true 时先在 UB 做 Relu（首消费者是 V），false 时直接 MTE3 搬出（首消费者是 MTE3），只等 MTE3 保护不了 Relu。按同一条件选择合法等待，或用已证明的同步链覆盖所有消费者；不能无条件多加两个 Wait 去消耗仅发布一次的计数。return/break/continue、尾轮和空核不能让仍在等待的对端失约，但补一个 Set 也不能伪造数据就绪：空任务要么让消费者跳过读取，要么先产生零或恒等结果再发布，或双方一致跳过整期协议。多余 Set 会污染下一期或积压溢出，不只是浪费。

**零任务边界与验收。** L=0 的空任务不发起首轮搬入，L=1 只执行一次完整任务，L>1 才有相邻轮的重叠机会。两趟或多轮结构的验收用例必须覆盖轮数 ≥2：轮数为 1 时跨轮账目的错误恰好不可见；只打印尾部日志还会把"逐条通过"误读成"整体挂死"，探针输出要放开。

## 验证与边界

- 实测（310P3，CANN 9.1.0）：softmax 反传 chunk=1 通过（err=1.846e-02）、chunk=2 超时 507014；pass1 量子末尾按同守卫回填 C/D 后，两 chunk 用例 err=1.889e-04 与 9.529e-04。
- 实测（310P3，CANN 9.1.0）：FA 反传 ND=2 修前 `.dq ERR=3.040e-01` 或 EE9999 挂死；改逐轮配对后并入回归 48/50，残余 2 案与本缺陷无关。该修复是整体重写的一部分，非单因素对照，配对纪律不依赖那次归因。
- 两个方向各自独立计数，只补一个（如只补 MTE3_MTE2）仍会悬挂；把 507014 当环境问题重试无效，账目错误是确定性的。
- 未验证：多核并发下跨核共享资源的账目、ND≥3、MTE2_S 标量消费者死锁等同族其他形态；507014 的看门狗触发条件未在机制层确认，结论来自对照实验。

## 来源与关联

- 来源：event_counting_debt_across_chunks_deadlock.md（`ops/ascendc/runbooks/runtime/`），支持欠账形态、507014 信号与对称回填配方。
- 来源：ee9999_token_set_wait_unpaired_mte1.md（`ops/ascendc/runbooks/runtime/`），支持多 set 单 wait 的两种表型与逐轮配对纪律。
- 来源：conditional_consumers_and_empty_publication.md（`ops/ascendc/guides/synchronization/`），支持条件消费者、空分支发布与计数容量的结论。
- 来源：tiled_pipeline_event_lifecycle.md（`ops/ascendc/guides/synchronization/`），支持零任务边界与事件生命周期核对项。
- 各引擎事件方向与配对表见 [HardEvent 按生产者到消费者方向确定](../../implementation/sync-and-pipeline/event-direction-producer-consumer.md)；事件 id 池容量见 [事件 id 池只有 8 个](event-id-pool-exhaustion-hang.md)；TBuf 流水的显式事件模板见 [TBuf 流水的显式 SetFlag/WaitFlag 模板与事件 id 规则](../../implementation/sync-and-pipeline/manual-tbuf-pipeline-explicit-events.md)。
