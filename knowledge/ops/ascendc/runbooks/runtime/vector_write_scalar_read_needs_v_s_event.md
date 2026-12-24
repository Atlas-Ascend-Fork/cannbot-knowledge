---
type: Runbook
title: 向量写后标量读：V 与 S 之间需 V_S 事件
description: Vector 指令写 UB 后由标量 GetValue/SetValue 读取时，PipeBarrier<PIPE_V> 只排 V 队列内部顺序，必须在
  V 与 S 之间插 HardEvent::V_S，否则标量可能读到旧值。
tags:
- task.implementation
- topic.activation
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-12T01:50:39Z'
platforms:
- 310b
---

# 向量写后标量读：V 与 S 之间需 V_S 事件

## 现象

AdaIN2DBackward 主 kernel 的 Phase1 用 `Duplicate`（V 队列）把 per-channel 累加器清零，随后在平面循环里用标量 `chanb.GetValue(c)` / `chanw.SetValue(c, ...)`（S 队列）累加；每个平面末尾用 `ReduceSum`（V）归约后再 `GetValue`（S）。

初版在清零后只有：

```cpp
Duplicate(chanb, 0.0f, cpad_);
Duplicate(chanw, 0.0f, cpad_);
PipeBarrier<PIPE_V>();

uint32_t c = my_start_ % C_;
```

`ReduceSum → GetValue` 处已有显式 `SetFlag<HardEvent::V_S>/WaitFlag<HardEvent::V_S>`，但 `Duplicate → 首次 GetValue` 之间没有；`PipeBarrier<PIPE_V>` 只保证 V 队列内部顺序，不会让 S 队列等待 V 完成。该问题在设计审阅时发现，未留下运行时报错；对照 `LoadAux` 里 mean/std 的 `Cast → GetValue` 已有 V_S，说明同一 kernel 内的同步规则是一致的，只是通道清零处漏了。

## 适用场景

- 工程形态：AscendC kernel 在 UB 上做「向量初始化/计算 → 标量读写」的混合流水（reduction 标量握手、per-channel 累加、参数表写入）。
- API 路径：`Duplicate`/`ReduceSum`/`Cast`（V pipe）→ `LocalTensor::GetValue/SetValue`（S pipe）。
- 已验证平台：310B / dav-m300（DAV_3002）+ CANN 8.5.1。
- 粒度：UB 内同一 buffer 的生产者（V）与消费者（S）。
- 路线优先级：safety_fallback（必须显式 V_S，不能依赖 PipeBarrier<PIPE_V>）。
- 不适用：纯 V→V 或纯 S→S 的依赖（前者用 PipeBarrier<PIPE_V>，后者天然有序）；V→MTE3 用 `V_MTE3`。

## 根因

`PipeBarrier<PIPE_V>` 只在向量队列内部建立一个执行屏障，不跨到标量（S）队列；标量 `GetValue` 是一条 S 指令，若没有 `V_S` 事件对，硬件允许它在向量 `Duplicate` 完成前发射，从而读到累加器清零前的旧 UB 内容。

机制：AscendC 的跨 pipe 依赖必须用 `SetFlag<HardEvent::V_S>(id)` + `WaitFlag<HardEvent::V_S>(id)` 建立生产者-消费者事件；`PipeBarrier` 不携带跨 pipe 的等待语义。本 kernel 的 `ReduceSum → GetValue` 之所以正确，是因为那里显式做了 V_S；通道清零后的首次 `GetValue` 没有，属于同类依赖的遗漏。

## 解决配方

Before：

```cpp
Duplicate(ones, 1.0f, ADB_LANES);
Duplicate(chanb, 0.0f, cpad_);
Duplicate(chanw, 0.0f, cpad_);
PipeBarrier<PIPE_V>();

uint32_t c = my_start_ % C_;
```

After：

```cpp
Duplicate(ones, 1.0f, ADB_LANES);
Duplicate(chanb, 0.0f, cpad_);
Duplicate(chanw, 0.0f, cpad_);
PipeBarrier<PIPE_V>();
SetFlag<HardEvent::V_S>(0);   // 标量读取 chanb/chanw 前等待向量写完成
WaitFlag<HardEvent::V_S>(0);

uint32_t c = my_start_ % C_;
```

同一模式适用于所有「V 写 UB → S 读 UB」的位置；本 kernel 中 `ReduceSum(...) → redg.GetValue(0)`、`Cast(...) → mean_f_.GetValue(pid)` 处已有同样的 V_S 对。

## 设计决策

- 用显式 V_S 而不是在每个平面循环里重复加：清零只发生一次，V_S 放在清零之后即可；平面内的每次标量累加都发生在首次读之后，同一条 S 队列内部有序。
- event id 用 0：kernel 内没有并行嵌套的 V_S 依赖，单一 id 足够；若未来有多个并发事件需分配不同 id。
- `PipeBarrier<PIPE_V>` 仍保留：它保证多个 `Duplicate` 之间以及后续 V 指令的顺序，V_S 只负责跨队列那一段。

## 系统信息

- 平台：Ascend310B1 / dav-m300（DAV_3002）+ CANN 8.5.1。
- 形态：主 kernel Phase1（tile 归约 + ReduceSum 标量握手 + per-channel 标量累加），Phase2 独立做逐元素输出。
- 同步：核内只用 PipeBarrier 与 V_S / S_MTE3 / MTE2_V 事件对；无 CrossCore/SyncAll。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 修正后编译/安装 PASS，最终精度 82/82 通过（含 C 非对齐、std=0、subnormal、非对齐 shape）。来源平台：310b；证据等级：tool_observed。
- 最终 pytest 4 项全过；确定性测试逐位一致（两次调用 `torch.equal`）。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 未决项：没有在缺 V_S 的版本上复现旧值读取（设计期即修正），因此「不修会错」是依据 AscendC 事件语义的推断，不是本 trace 的故障观测。
- 该规则只覆盖 V→S；S→V（标量写参数后向量读）需要 `S_V`，V→MTE3 需要 `V_MTE3`，不能混用。
- 若编译器/框架在 TQue 的 EnQue/DeQue 中隐式插入了正确的同步，某些写法可能「碰巧正确」；不要依赖隐式行为，跨 pipe 依赖显式写。

## 坏实践

- 用 `PipeBarrier<PIPE_V>` 代替 V_S 来同步「向量写、标量读」——PipeBarrier 不跨 pipe，标量仍可能提前读。
- 在循环尾统一加屏障「兜底」——会拖慢所有迭代，且不保证标量读的具体生产者已完成；应按依赖点插事件。

## 误诊

- 若 per-channel 累加偶发偏差（尤其首个平面），容易怀疑 ReduceSum 或索引；先检查「清零/初始化（V）→ 首次标量读（S）」之间是否有 V_S，再看 ReduceSum→GetValue 的 V_S 是否齐全。

