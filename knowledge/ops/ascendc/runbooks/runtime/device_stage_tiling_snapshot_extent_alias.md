---
type: Runbook
title: "Host tiling 列宽正确，Vector stage 为什么只算了前 16 列？"
description: "同一 tile 对照 Host、设备 caller、stage Init 返回后和实际消费点的列宽。调用者推进到下一 tile 时，让未完成的 stage 继续使用自己的值快照。"
tags: [task.debugging, topic.tiling, topic.memory]
status: stable
sources: []
created_at: '2026-12-03T12:50:00Z'
updated_at: '2026-12-03T12:50:00Z'
platforms: ["950"]
---

# Host tiling 列宽正确，Vector stage 为什么只算了前 16 列？

## 现象

Host 发出的 tile 宽为 64。AIV 在调用点和 stage 的 `Init` 返回后都能读到 64，乘二结果却只有前 16 列正确。把字段观测移到乘法实际使用列数的地方，读数变成了 16，恰好等于下一 tile 的宽度。

## 适用场景

Ascend950DT、CANN 9.1.0、单块直调 AIV 内核。调用者在同一个作用域里复用一个可变 tiling 结构体，旧 tile 的 stage 要在该结构体推进后继续使用初始化时的字段。验证使用 FP32 乘二，输出固定容纳 64 个元素。本例适用粒度为 `exact_task`，推荐先在消费点保存字段快照（`recommended_fastpath`）。

## 判别方法

1. 用可区分的数值标记本 tile 和下一 tile，如 64 和 16。在同一次发射中保留 Host 参数、设备调用点、stage 初始化返回后和实际消费时的列宽，并记录 block、subblock 和最终结果。
2. 若调用点和初始化返回后的读数均正确，检查 stage 留下的是哪个对象。下例的调用者和快照在消费时都还存活。调用者推进后，两者持有不同 tile 的列宽。
3. 将消费指针改回 stage 自有快照，保持推进时机、输入、其余代码和输出比较器相同。也可直接以值成员供 stage 消费。

以下为实测修复处。两版均先拷贝 `caller`，差异只在随后的指针绑定。

```diff
 owned = caller;
-selected = &caller;
+selected = &owned;
```

调用侧执行 `stage.Init(caller)` 后，推进分支执行 `caller.extent = caller.nextExtent`。乘法的有效长度由 `stage.Width()` 读取的 `selected->extent` 决定。

## 验证信号

输入为 1 到 64。参考输出的前 extent 个元素乘二，其余为零。逐个比较全部 64 个 FP32 元素，要求精确相等。表中三项按正常、注入、修复顺序排列，均为同一张 950DT 的设备读回。（来源平台：950；证据等级：tool_observed）

| 本宽、下一宽及调度 | 消费宽 | 最终输出错数 | 最大绝对误差 |
| --- | --- | --- | --- |
| 64、16，推进 | 64 / 16 / 64 | 0 / 48 / 0 | 0 / 128 / 0 |
| 16、16，推进 | 16 / 16 / 16 | 0 / 0 / 0 | 0 / 0 / 0 |
| 32、8，保留当前 tile | 32 / 32 / 32 | 0 / 0 / 0 | 0 / 0 / 0 |

触发例的三版在 AIV block 0、subblock 0 读到同样的调用点字段 `(64,16)`、初始化返回后的字段 `(64,16)` 和推进后调用者宽 16。注入版消费 16 时，stage 自有快照仍为 64，输出下标 16–63 留在零。修复后下标 16 和 63 分别为 34 和 128。（来源平台：950；证据等级：tool_observed）

## 失效边界

本次构造的是调用者合法更新字段导致的别名错误。起始 ABI、内存生命周期、跨核分派及其他编译器行为均需要各自的证据。若调用点就读错，先查发射和解析。若两个 tile 的列宽相同，即便引用了错误对象也可能得到正确输出。
