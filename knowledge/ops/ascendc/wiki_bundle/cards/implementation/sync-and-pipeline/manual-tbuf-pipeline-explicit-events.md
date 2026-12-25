---
title: TBuf 流水必须用显式 SetFlag、WaitFlag 建跨管序，PIPE_ALL 当不了 MTE2 到 V 的屏障
summary: TBuf 做驻留缓冲的搬入、计算、搬出流水里，PipeBarrier<PIPE_ALL> 保证不了 MTE2 到 V 的完成序，实测编译能过、运行静默崩 507015。正确模板是 Init 阶段循环外取一次事件 id，阶段边界用 SetFlag、WaitFlag 配对；事件 id 从有限池分配，逐迭代重取会耗尽。
use_when:
  - kernel 用 TBuf<VECCALC> 而非 TQue 组织搬入、计算、搬出的循环
  - TBuf 加 PipeBarrier<PIPE_ALL> 的写法编译无错，运行却在流同步处静默崩 507015
  - 想给逐行循环里的 DataCopy 到向量计算之间补一道屏障
platforms: [a3, 950]
exec_model: [simd]
scope: [kernel]
tags: [domain/synchronization, domain/data-movement, symptom/crash, symptom/device-error, mechanism/pipe-dependency, mechanism/event-counting, technique/explicit-sync, api/TBuf, api/SetFlag, api/WaitFlag, api/FetchEventID, error/507015]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/p_p75_manual_tbuf_pipeline_with_explicit_setflag_waitf.md
---

# TBuf 流水必须用显式 SetFlag、WaitFlag 建跨管序，PIPE_ALL 当不了 MTE2 到 V 的屏障

## 适用条件

- 用 TBuf（而非 TQue）驻留数据的纯向量流水 kernel：DataCopy 搬入、向量计算、DataCopy 搬出，逐行或逐 tile 循环。选 TBuf 的理由通常是多缓冲跨阶段别名、内层循环常驻，这类约束 TQue 的固定深度表达不了。
- 实测平台是 910 系列 V220（a3）：TBuf 加 PIPE_ALL 的写法全用例静默崩 507015，换成显式事件后全过；来源同时标注该模式在 A5（950）上大概率适用，属推断，未复验。
- 不覆盖 TQue 自动流水的队列语义，不覆盖标量管读序（MTE2 到 S 有单独的卡），也不覆盖跨核同步。

## 要点

**先认出会崩的写法。** TBuf 流水里用 `PipeBarrier<PIPE_ALL>()` 顶替跨管同步：

```cpp
DataCopyPad(a, gmX_[r * H_], cp, padParams_);
PipeBarrier<PIPE_ALL>();                    // 保证不了 MTE2 完成
Cast(b, a, RoundMode::CAST_NONE, H_);       // V 可能先于 MTE2 完成发射
```

编译无错，运行期向量算子读到未落地的数据，表现为静默崩溃 507015。PIPE_ALL 在这里不携带 MTE2 到 V 的完成保证，TBuf 又没有 TQue 的隐式队列同步，两者叠加就是这条陷阱。

**换成显式事件对。** 事件 id 在 Init 里取一次，循环内每个阶段边界一对 SetFlag、WaitFlag：

```cpp
__aicore__ inline void Init(GM_ADDR x, GM_ADDR y) {
    // ...
    pipe_.InitBuffer(bufA_, perRowBytes);        // TBuf，非 TQue
    pipe_.InitBuffer(bufB_, perRowBytes);
    evMte2V_ = GetTPipePtr()->FetchEventID(HardEvent::MTE2_V);   // 循环外取一次
    evVMte3_ = GetTPipePtr()->FetchEventID(HardEvent::V_MTE3);
}

__aicore__ inline void Process() {
    for (int r = 0; r < numRows_; ++r) {
        LocalTensor<T> a = bufA_.Get<T>();
        LocalTensor<T> b = bufB_.Get<T>();
        DataCopyPad(a, gmX_[r * H_], copyParams_, padParams_);
        SetFlag<HardEvent::MTE2_V>(evMte2V_);    // 搬入完成
        WaitFlag<HardEvent::MTE2_V>(evMte2V_);   // V 等搬入
        Cast(b, a, RoundMode::CAST_NONE, H_);    // 向量计算
        SetFlag<HardEvent::V_MTE3>(evVMte3_);    // 计算完成
        WaitFlag<HardEvent::V_MTE3>(evVMte3_);   // MTE3 等计算
        DataCopy(gmY_[r * H_], b, H_);
    }
}
```

**四条规则。** 一，事件 id 循环外取一次：FetchEventID 从有限池分配，逐迭代重取会耗尽池。二，每个 SetFlag 在下一阶段边界配一个 WaitFlag，缺配对的后果是静默停等或竞争。三，两个 TBuf 参与同一次 MTE2 到 V 交接时，两笔搬完共用一个 SetFlag 加一个 WaitFlag，屏障按阶段计，不按缓冲计。四，计算段里有标量依赖时，中间补 S_V、V_S 事件对。

**什么时候该用 TQue。** 常规逐点、cast、跨步拷贝链的数据流能干净地套进三段流水时，TQue 的自动轮转写起来更省、性能相当，优先 TQue；TBuf 加显式事件留给 TQue 表达不了的布局约束。动手前按这个次序选，别为了统一写法把整条链换成手工同步。

## 验证与边界

- 910 系列 V220（a3）实测：一个多掩码注意力聚合算子用 TBuf 加 PIPE_ALL 时全用例静默崩 507015，换成 MTE2_V、V_MTE3 事件对后 50/50 全过、确定性用例 100/100；另一个算子在同一陷阱上耗时良久后用同模板获救。单平台单算子观测。
- 950（A5）的适用性是推断，未复验；上 950 前先用最小用例验证 PIPE_ALL 是否同样不保证跨管序。
- PIPE_ALL 在别的位置（非 TBuf 流水的跨管交接点）有别的语义，本卡的结论只覆盖 TBuf 流水的 MTE2 到 V、V 到 MTE3 交接。
- 事件 id 池的容量、轮转与跨迭代配平规则见相关卡；本卡只要求循环外取一次、逐对配平这两个最小条件。

## 来源与关联

- 来源：p_p75_manual_tbuf_pipeline_with_explicit_setflag_waitf.md（`ops/ascendc/optimizations/`），支持反模式形态、事件模板与四条规则，以及 a3 V220 的实测数据。
- 同类陷阱的调试视角见 [TBuf 没有隐式同步](../../debugging/runtime-faults/err-507015-tbuf-missing-sync.md)。
- 事件 id 池耗尽的静默挂死见 [事件 id 池耗尽的静默挂死](../../debugging/runtime-faults/event-id-pool-exhaustion-hang.md)。
- 跨迭代的事件配平见 [SetFlag/WaitFlag 逐轮配平](../../debugging/runtime-faults/err-507014-setflag-waitflag-pair.md)。
- 标量管读序的栅栏见 [标量读 GM 数据的同步规则](scalar-read-dma-sync.md)。
