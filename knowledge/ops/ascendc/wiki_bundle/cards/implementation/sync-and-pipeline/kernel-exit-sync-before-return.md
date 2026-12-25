---
title: kernel 末尾的 MTE2_S、MTE3_S 同步不可由 aclrtSynchronizeStream 代替
summary: Scalar 发出 DataCopy 描述符后即可退出 kernel，host 的流同步只保证 stream 上任务排队完成，保证不了核内 MTE 管线搬完。DMA 探针 kernel 删掉末尾 PipeBarrier 加 MTE2_S、MTE3_S 事件对后，小数据量带宽实测虚高约 1.1%，数据量大时差异不可见。为压同步开销删这段同步会测到未完成的搬运。
use_when:
  - DMA 带宽探针或需要精确计量 MTE2、MTE3 完成时机的 kernel，删了末尾同步改靠流同步兜底
  - 小数据量的带宽测量值比预期偏高，大数据量看不出差异
  - 评审里有人提议删掉 kernel 结尾的 PipeBarrier 和 SetFlag、WaitFlag 事件对
platforms: [950]
exec_model: []
scope: [kernel]
tags: [domain/synchronization, domain/profiling, symptom/test-false-pass, mechanism/pipe-dependency, technique/explicit-sync, api/PipeBarrier, api/SetFlag, api/WaitFlag, api/FetchEventID, api/aclrtSynchronizeStream]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/mte2_s_mte3_s_stream_sync.md
---

# kernel 末尾的 MTE2_S、MTE3_S 同步不可由 aclrtSynchronizeStream 代替

## 适用条件

- kernel 直调、用 NPU event 或引擎级计时测 MTE2、MTE3 搬运完成时机的探针与计量 kernel；任何要求数据在 kernel 返回前确实写完的场景同理。
- 在 Ascend950PR、CANN 9.1.0 上经保留与删除的 A/B 实测。aclnn op_host 流程下 aclrtSynchronizeStream 的语义未在该流程实测，推断保留末尾同步的结论可迁移。
- 不覆盖多核共享 GM 的可见性问题（那要 SyncAll 一类核间同步），也不覆盖标量读 DMA 数据的读序栅栏，后者有单独的卡。

## 要点

**删掉末尾同步的症状是测量虚高。** GM 到 UB 纯读带宽探针（DataCopy 循环）删掉末尾同步块、改由 host 的 aclrtSynchronizeStream 兜底后，小数据量（112MB）best-of-5 NPU event 带宽相对虚高约 1.1%，大数据量（1.75GB）基本不变。写侧探针对称地受 MTE3_S 影响。数据量越大差异越不可见，因此这个误差专挑小数据量的测量结论下手。

**保留这段同步。** 读侧与写侧的结尾写法：

```cpp
// 读侧探针结尾
PipeBarrier<PIPE_MTE2>();
event_t eventId = static_cast<event_t>(GetTPipePtr()->FetchEventID(HardEvent::MTE2_S));
SetFlag<HardEvent::MTE2_S>(eventId);
WaitFlag<HardEvent::MTE2_S>(eventId);

// 写侧探针结尾
PipeBarrier<PIPE_MTE3>();
event_t eventId = static_cast<event_t>(GetTPipePtr()->FetchEventID(HardEvent::MTE3_S));
SetFlag<HardEvent::MTE3_S>(eventId);
WaitFlag<HardEvent::MTE3_S>(eventId);
```

**机制解释。** kernel 内 MTE2、MTE3 管线的 DataCopy 是异步发出的，Scalar 发出描述符后即可退出 kernel；没有末尾的事件对时，Scalar 可能在管线搬完之前退出，stream sync 返回时部分搬运未完成，测得带宽虚高。这一解释属根因推断，实测支撑是带宽差异的间接证据，没有搬运未完成的确定性数据。要精确带宽时保留同步、改用引擎级计时采集纯 MTE 时间：恢复同步后 best-of-50 NPU event 与引擎级口径（CST_PERF 指标）仅差约 0.7%。

**判别实验。** 对同一 kernel 做保留与删除末尾同步的 A/B，小数据量与大数据量各测一组；恢复同步后再用更多次数的 NPU event 与引擎级计时交叉校验口径。A/B 两侧用同一份二进制、只切同步块。

## 验证与边界

- Ascend950PR、CANN 9.1.0 的 kernel 直调探针实测：删除后小数据量带宽相对约 +1.1%，大数据量基本不变；恢复后两种计时口径差约 0.7%。
- aclnn op_host 流程未实测，推断保留末尾同步跨流程有效；换 CANN 版本或换平台先复核一次小数据量的 A/B 再采信。
- “搬运未完成”的机制是带宽差异的间接证据，缺确定性校验；结论按“保留同步”执行，不依赖该解释的细节。
- 该同步是正确性同步，同步开销本身就是计量对象的一部分；用删同步的方式压开销，得到的是更快的假读数，不是更快的 kernel。

## 来源与关联

- 来源：mte2_s_mte3_s_stream_sync.md（`ops/ascendc/runbooks/compilation/`），支持全部现象、同步块写法与 A/B 数据。
- 标量读 DMA 数据的读序栅栏见 [标量读 GM 数据的同步规则](scalar-read-dma-sync.md)。
- 计时口径与去首跑取中位数的纪律见 [计时口径：event 只计 kernel、去首跑取中位数](../../optimization/profiling/kernel-only-median-timing.md)。
- 事件方向与配对规则见 [HardEvent 按生产者到消费者方向选](event-direction-producer-consumer.md)。
