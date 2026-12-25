---
title: arch35 的 HardEvent 没有 FIX_V：Fixpipe 到 Vector 的显式同步编不过
summary: arch35（DAV_3510）的 HardEvent 枚举没有 FIX_V 成员，SetFlag/WaitFlag 直接编译失败。CANN 9.1.0 的 kernel_event.h 里 FIX_V 与 V_FIX 仅在 __NPU_ARCH__ 为 5102 或 3003 时定义，arch35 没有 Fixpipe 到 Vector 方向的事件。骨架阶段移除该显式同步，Cube 到 Vector 的自动同步改用 TQue 队列。
use_when:
  - error: no member named 'FIX_V' in 'AscendC::HardEvent'
  - 从其他架构样例照抄了 SetFlag<HardEvent::FIX_V> 做 Fixpipe 之后的 Vector 侧同步
  - 换拼写、补 include 都无效，报错不变
platforms: [950]
exec_model: []
scope: [kernel]
tags: [domain/synchronization, symptom/compile-error, mechanism/pipe-dependency, mechanism/api-difference, api/SetFlag, api/HardEvent]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/arch35_hard_event_no_fix_v.md
---

# arch35 的 HardEvent 没有 FIX_V：Fixpipe 到 Vector 的显式同步编不过

## 适用条件

- Ascend950PR（arch35/DAV_3510，`__NPU_ARCH__` 3510）加 CANN 9.1.0 编译期验证；适用于该架构上想在 Fixpipe 之后接 Vector 计算的 kernel。
- `__NPU_ARCH__` 5102/3003 架构上 FIX_V 存在，不受此卡约束（由头文件条件编译推断，未实测）。
- 移除显式同步后的运行期正确性不在编译结论内，见验证与边界。

## 要点

**判别。** Cube 通路 kernel（Load3D 进图 → Mmad → Fixpipe 落 UB → Vector 侧 Add）在 Fixpipe 之后写跨管道同步：

```cpp
event_t fixEvent = static_cast<event_t>(GetTPipePtr()->FetchEventID(HardEvent::FIX_V));
SetFlag<HardEvent::FIX_V>(fixEvent);
WaitFlag<HardEvent::FIX_V>(fixEvent);
```

编译报 `error: no member named 'FIX_V' in 'AscendC::HardEvent'`。枚举类型存在、拼写与 include 都没有问题，是这个成员被架构条件编译排除了：CANN 9.1.0 `kernel_event.h` 里 `FIX_V`、`V_FIX` 包在 `#if __NPU_ARCH__ == 5102 || __NPU_ARCH__ == 3003` 分支内。arch35 编译单元可用的 FIX 相关事件只有 M_FIX、FIX_M、MTE2_FIX、FIX_MTE2、FIX_MTE3、FIX_MTE1、FIX_FIX、FIX_S，没有 FIX 到 V 方向的成员。

**处理。** 移除这组显式 SetFlag/WaitFlag，骨架阶段依赖硬件隐式同步（Fixpipe 输出落 UB 后顺序执行）；后续迭代用 TQue（EnQue/DeQue）实现 Cube 到 Vector 的自动同步。不要换 MTE3_V/V_MTE3 顶着用：MTE3 是 UB 到 GM 的搬运管道，语义不匹配。

**预防。** 写跨管道事件前，先看目标架构 `kernel_event.h` 里哪些枚举成员被 `__NPU_ARCH__` 包裹，不从其他架构样例照抄事件名；arch35 上 Cube 与 Vector 的同步优先考虑 TQue 队列机制，少手写 SetFlag/WaitFlag。

## 验证与边界

- 实测（编译期）：移除显式 FIX_V 同步后全量重建，该报错消失，剩余错误为独立的 tilingkey 包装函数与 DataCopyPad 重载问题；枚举条件编译由 kernel_event.h 源码确认。
- 移除显式同步只保证编译通过：Fixpipe 到 Add 的数据依赖当时靠隐式同步，未经上板验证，若存在竞态须按设计改用 TQue。采用此写法时先在目标用例上确认无数据竞争。
- 5102/3003 上 FIX_V 可直接使用系头文件推断，未实测。

## 来源与关联

- 来源：arch35_hard_event_no_fix_v.md（`ops/ascendc/runbooks/compilation/`），支持报错形态、枚举条件编译与移除/换 TQue 的处置。
- HardEvent 的方向与各引擎配对规则见 [HardEvent 按真实的生产者到消费者方向确定，各引擎的配对表](../../implementation/sync-and-pipeline/event-direction-producer-consumer.md)。
- MIX 下 Cube/Vector 握手的托管抽象见 [MIX 下 pipe Reset 清全局事件池；Cube/Vector 握手优先托管抽象](../runtime-faults/err-507015-mix-cube-handshake.md)。
