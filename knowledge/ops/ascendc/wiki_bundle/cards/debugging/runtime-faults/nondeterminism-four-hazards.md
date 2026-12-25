---
title: 同一 kernel 两次运行结果不同：先判失败集合漂移，再查四类同步冒险
summary: 同一二进制两次运行结果不同时，先用失败集合签名分诊：集合每次漂移、误差量级跳变是竞争或未初始化，固定失败是数值逻辑错。竞争的来源有四类高频写法和一类跨阶段共用 buffer，各自有独立的判别信号与修法。
use_when:
  - 同一 kernel 二进制、同一输入，两次运行给出不同答案，输出量级为 1 时 max-abs 漂到 0.8
  - 多次运行失败用例集合每次都变，同一用例的 mismatch 在 0.02% 到 6.9% 之间跳
  - 标量循环向量化之后精度突然失败、回退优化又恢复，或单 tile 确定而多 tile 才出现非确定
  - SetFlag<HardEvent::MTE2_V> 写在 DataCopy 前面，拿不准 flag 该放在搬运之前还是之后
platforms: [950]
exec_model: [simd]
scope: [kernel]
tags: [domain/synchronization, symptom/nondeterministic, symptom/precision-mismatch, mechanism/pipe-dependency, mechanism/cross-iteration-race, mechanism/buffer-reuse, technique/probe, technique/ab-compare, api/SetFlag, api/DataCopy, api/SyncVtoS, api/SetValue]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/four_hazards_surfacing_only_as_nondeterminism.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/fa_950/concurrent_stage_shared_buffer_race.md
---

# 同一 kernel 两次运行结果不同：先判失败集合漂移，再查四类同步冒险

## 适用条件

- 现象是同一 kernel 二进制、同一输入，两次运行结果不同，或多次运行时失败用例集合漂移。成因在 kernel 内的同步写法，四类冒险各自独立出现、每一类都足以单独导致非确定。
- 四类冒险的形态与修复在 Ascend 950（Ascend950DT_9582）、CANN 9.1.0、AIV-only SIMD、fp32 上实测，证据是修复前后 10 个 shape 的差分对照。跨阶段共用 buffer 的竞争签名在 Ascend 950 的 SparseFlashAttention 上实测。
- 不覆盖跨 launch 竞争、跨核同步和以设备错误码（507035 等）为表现的故障；那些有各自的报错，本卡的现象是"不报错但答案变"。

## 要点

**先做签名分诊，再翻代码。**

| 观测 | 结论 |
| --- | --- |
| 失败用例集合每次运行都变，同一用例的误差量级跳变 | 竞争或未初始化，按下面四类冒险与共用 buffer 查 |
| 每次失败同一批用例，误差量级稳定 | 数值逻辑错，不是竞争 |
| 只有开了某特性的用例失败 | 该特性路径的逻辑错 |
| 单 tile 下失败 | 跳过初始化一类，循环体只跑一次也暴露 |
| 单 tile 确定、多 tile 才非确定 | 跨迭代竞争一类，退化配置测不到 |

性能优化（把标量循环向量化）之后精度突然失败是竞争的典型触发路径：标量逐元素读得快、紧跟同步，竞争窗口极窄，可能几十轮迭代都不暴露；向量化把窗口拉宽，立刻显形。此时先按签名判定，失败集合漂移就保留优化去修竞争，直接回退会丢掉本来正确的优化。

**冒险一：提前返回跳过缓冲初始化。** 在已有初始化代码的函数里插入提前 `return`（如按 phase 分派），会让后续路径带着未定义的 pad 尾参与归约或求均值，尾部的脏值在清零代码执行之前就落进结果。规则是先初始化后分派：grep 函数里的 `Duplicate(` 与 memset 类初始化，确认每个 `return` 都在它们下方；新加返回路径时写明它跳过了哪些 setup。

**冒险二：`SetFlag` 放在生产搬运之前。** MTE2 到 V 方向的生产者就是搬运本身，flag 必须跟在 `DataCopy` 之后；放在前面时 flag 已被满足，消费者与在途 DMA 竞争。V 到 MTE3 方向正好相反，生产者是前面的向量指令，Set 和 Wait 都在 store 之前，两种写法看起来对称，错的那个显得很合理。

```cpp
// 错误
SetFlag<HardEvent::MTE2_V>(id);
DataCopy(ub, gm, n);
WaitFlag<HardEvent::MTE2_V>(id);

// 正确
DataCopy(ub, gm, n);
SetFlag<HardEvent::MTE2_V>(id);
WaitFlag<HardEvent::MTE2_V>(id);
```

代码库里已有正确 helper（Set 后 Wait、在搬运之后调用）而别处是展开写法时，diff 两者可以定位错位：`grep -A1 'SetFlag<HardEvent::MTE2_V>' <file> | grep -c DataCopy`，非零说明存在错位屏障。零计数不能证明没有：`-A1` 只看下一行，SetFlag 与 DataCopy 之间隔了别的行就漏掉。

**冒险三：标量写向量缓冲缺 V 到 S 同步。** `Subs(uchw, uchw, mean, cA_)` 之后直接 `uchw.SetValue(i, 0.0f)`，没有 `SyncVtoS()`，是跨管道的写写冲突。周边代码在标量读之前有 `SyncVtoS()`，写之前漏掉最常见。判别：逐个检查对向量指令产出的缓冲做标量 `SetValue` 的位置，确认之前有 V 到 S 的同步。

**冒险四：跨迭代 WAR 缺 V 到 MTE2 同步。** 组合循环里下一轮的 `DataCopy` 覆盖 `acc` 时，上一轮的 `Add` 可能还在读它：

```cpp
for (int32_t t = 0; t < T; ++t) {
    DataCopy(acc, ws[off + t * cA], cA);      // 覆盖上一轮还在被读的 acc
    SetFlag<HardEvent::MTE2_V>(id);
    WaitFlag<HardEvent::MTE2_V>(id);
    Add(xb, xb, acc, cA);
    SyncVtoMTE2();                            // 缺它就是跨迭代 WAR
}
```

这一类在退化配置下测不到：单 tile 时循环体只执行一次，没有上一轮，kernel 完全确定。单核优先的排查阶梯仍然正确，但要记录它不覆盖跨迭代边，退化配置通过不是关于循环体的证据。

**跨阶段共用片上 buffer。** ring 流水在同一次调度调用里让不同阶段处理不同任务（cur、prev1、prev2），同一 AIV 上这些阶段的指令在不同管线重叠执行，源码顺序不等于执行顺序。两个并发阶段共用同一块 TBuf 就是写读竞争；ring 流水里的跨核 flag 通常只覆盖 workspace GM 的可见性，不覆盖片上 TBuf。判别：grep 出可疑 buffer 的全部使用点，对照调度函数确认读写双方是否分派给不同任务，再确认两阶段之间没有覆盖该 buffer 的显式事件。修复首选拆成专用 buffer 并在注释写明不可复用的原因；容量不够才加跨阶段同步，代价是串行化两个本可并发的阶段。同类共用常常不止一处，修完一处把清单过一遍。

**三个定位对照。** 一是把配置缩到已知正确的原路径（如单 tile 回到改动前的路径），两轮位级一致后，后续所有分歧都归因于新代码；二是退化轴对真实轴（1 tile 对多 tile），分离"机制错了"和"切分错了"；三是 dump 中间 GM buffer 而不只看输出：workspace 位级一致而输出不同，说明生产阶段无恙，故障锁定在消费阶段的 UB 状态，这一条能一次否掉所有"屏障没生效"的假设。

**验收用多次运行。** 修复后连跑三次精度：全过且结果位级一致，竞争已消除；仍有失败但集合稳定，另有逻辑错，与竞争无关；集合仍漂移，还有没找到的共用 buffer。一次改动同时含竞争修复与性能优化时做 A/B 分离，避免把收益记错账。

## 验证与边界

- 四类冒险：Ascend950DT_9582、CANN 9.1.0、AIV-only SIMD、fp32。修复后三次运行 10/10 shape 位级一致，与单块参考差 2.136e-07（约 1.8 fp32 ULP）。该算子的产品精度未验证（其参照真值不可再生），精度结论只限这组差分，不能当作产品通过的证明。
- 共用 buffer 竞争：Ascend950DT 上的 SparseFlashAttention，标量消费长期潜伏、向量化后立刻显形，拆专用 buffer 后 37/37 通过；仅修竞争时性能与基线一致，全部收益来自向量化。
- `set_cmpmask` 之外的 grep 启发式都只做定位不做证明：`grep -A1` 的零计数不是无缺陷证明。
- 删除"没有消费点"的 TQue 属于行为变更：TQue 的数量会影响隐式分配的事件编号，删掉会破坏其它 buffer 的同步闭环，出现小幅但稳定的精度偏差。
- 高阶 API 的工作区（如 softmax 类 API 的公共临时区）整块属于它，不要在其中另辟偏移当自由空间。
- fp16、bf16 路径与其他 SoC 未单独验证，机制推断可迁移，换平台后按同样的签名分诊重新确认。

## 来源与关联

- 来源：four_hazards_surfacing_only_as_nondeterminism.md（`ops/ascendc/runbooks/runtime/`），支持四类冒险的形态、代码样例与定位对照。
- 来源：concurrent_stage_shared_buffer_race.md（`ops/ascendc/optimizations/ascendc_performance_strategy/fa_950/`），支持失败集合漂移签名、共用 buffer 的判别步骤与修复。
- SetFlag/WaitFlag 逐轮配平与事件发布的更多边界见 [SetFlag/WaitFlag 逐轮配平](err-507014-setflag-waitflag-pair.md)。
- 跨迭代、跨阶段复用缓冲的读写竞争见 [跨迭代缓冲复用竞争](loop-carried-buffer-reuse-race.md)。
- TBuf 没有隐式同步的机制背景见 [TBuf 缺隐式同步](err-507015-tbuf-missing-sync.md)。
- 确定性的度量口径见 [确定性与位级等价的度量](../../precision/verification/determinism-bitwise-equivalence.md)。
