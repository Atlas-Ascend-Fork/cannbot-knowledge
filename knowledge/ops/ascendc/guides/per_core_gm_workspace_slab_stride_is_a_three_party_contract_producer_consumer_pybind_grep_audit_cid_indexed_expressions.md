---
type: Guide
title: "Per-core GM workspace slab stride is a three-party contract (producer/consumer/pybind) — grep-audit cid-indexed expressions"
description: "Slab stride mismatch between producer class, consumer class and allocator is invisible to single-core numeric probes and multi-core marker probes (cid=0 coincides; markers are addressing-blind). Grep-audit every cid* expression; one multi-core probe must check numerics. Found on 11_BigBirdAttention ws2 (+4096 vs +2048)."
tags: [task.debugging, topic.implementation.pipeline, topic.memory]
status: draft
sources: []
created_at: "2026-09-26T12:23:46Z"
updated_at: "2026-12-03T08:02:00Z"
platforms: ["950"]
aliases:
- OL-614
---

> **来源说明（2026-10-15）**：本卡内容来自车队私有实测/推理，暂无可公开复核的原始出处；按社区评审要求降为 draft，待补可复核来源后回升。
# Per-core GM workspace slab stride is a three-party contract (producer/consumer/pybind) — grep-audit cid-indexed expressions

## Evidence

- **run_id**: 5450b083-4f53-4620-a1b2-8656e7bb9889
- **soc**: Ascend950DT_9582
- **clock**: 2026-09-26T12:23Z
- **trigger**: 11_BigBirdAttention: end-to-end kernel read found ws2 slab stride mismatch (cube+4096/vec+2048/pybind+4096)

## 现象 / 触发
MIX kernel with per-core GM workspace slabs: AIC read P tiles at
`cid*(slab+4096)+tile*2048` (its own constant) while the AIV wrote them at
`cid*(slab+2048)+tile*2048`, pybind allocating `grid*(slab+4096)`. cid=0 coincides, so
single-core probes pass numerically; cid>=1 the AIC reads zeros -> O'=0 -> zero output
rows for all cores>0. Multi-core probes that check only progress markers also pass.

## 修法 / 规则
One-line stride alignment across all three sites. The cheap detector is a grep-audit:
enumerate every `cid *`-indexed GM expression in producer, consumer, and allocator, and
assert the slab-stride expression is textually/semantically identical. At least one
multi-core probe must check NUMERICS of a cid>=1 core's output (markers are blind to
addressing bugs).

在非零核上逐项比较生产者与消费者的地址，检查同时存活的区间是否相交。

先按实际 launch 列出任务到 owner 核组、AIC/AIV lane 及 ring slot 的映射。任务少于核组数时检查零任务核是否仍进入写路径，任务多于核组数时检查槽回绕和最大可达 slot。分配端、生产端和消费端分别把 owner、slot、行内偏移换成字节。对每个可达 owner 和 slot，用最大起始偏移加该路径的实际访问长度核对分配上界，并检查同时存活的槽区间是否重叠。验证时用不同 owner、任务和 slot 的数值标记，至少核对一个非零 owner 及回绕后的最后一槽。

## 按核检查任务数变化后的实际写入范围

在 Ascend950DT / CANN 9.1.0 上，用四个 AIV 生产 block 和四个后续消费 block 共享 1088 B 已初始化的工作区。首尾各留 32 B 守卫，中间每个逻辑 owner 独占 256 B，含两个 32 B 槽。每轮每个活跃 owner 写入一个任务的八个位置标记；该轮写完后，独立消费 kernel 从约定的槽取数。两端记录 `GetBlockIdx()`、任务号、槽号和实际搬运的半开地址区间。同一 owner 每两轮复用一次同一槽。

Host 和消费者的每核步长均固定为 256 B。每个字为 4 B，只将生产者步长改为 320 B。以下单行恢复为 256 B 后重新编译，三版均按同一任务的参考值逐字比较。

```diff
-constexpr uint32_t kProducerWords = 80;
+constexpr uint32_t kProducerWords = 64;
```

| 任务数 | 正常、变体、修复的消费错字数 | 变体中各 owner 实际写入的最大右端，距分配基址的字节数 |
| --- | --- | --- |
| 1 | 0、0、0 / 8 | 64，其余三个 owner 均未写 |
| 2 | 0、8、0 / 16 | 64、384，其余两个 owner 均未写 |
| 4 | 0、24、0 / 32 | 64、384、704、1024 |
| 9 | 0、48、0 / 72 | 96、416、736、1056 |
| 13 | 0、72、0 / 104 | 96、416、736、1056 |

4 个任务时四个 owner 首次全部参与，每个 owner 写槽 0。9 个任务时，最后一个任务由 owner 0 再次写槽 0；逐轮核对可分辨同一地址上的两次数据。两次实验共取得 18 次完整读回并正常退出。

13 任务正常版与修复版的四个最大右端均为 96、352、608、864 B。以 owner 3 为例，变体最后一个槽写入 [1024,1056)，消费者却读取 [832,864) 的初始值。各轮完整读回均显示没有其他 owner 的区域或外侧守卫被改写。因而核对到的首差是生产与消费步长不同；要定位实际的跨核覆盖，还需找到两核同时存活且相交的写区。
