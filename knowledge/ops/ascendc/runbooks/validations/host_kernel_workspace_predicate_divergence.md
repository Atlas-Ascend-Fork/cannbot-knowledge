---
type: Runbook
title: "按 dtype 和 bias 核对 workspace 申请量与写入需求"
description: "Host 与 Kernel 的 bias 分支不一致时，用足额缓冲区对照声明、设备所需字节和预检结果，区分条件漏配与真实越界写入。"
tags: [task.debugging, topic.memory, topic.tiling]
status: stable
sources: []
created_at: '2026-12-03T12:52:00Z'
updated_at: '2026-12-03T12:52:00Z'
platforms: ["950"]
---

# 按 dtype 和 bias 核对 workspace 申请量与写入需求

## 现象

AIV 的 FP16 和 BF16 路径都要在有 bias 时保存 32 个 FP32 accumulator。Host 若仍将 FP16 排除在该段的分配条件之外，FP16 有 bias 的发射声明仅有 512 字节，而设备需要覆盖到偏移 640。这时即使算子原有的数值检查通过，也只能说明被检查的输出符合参考值。

## 适用场景

Ascend950DT、CANN 9.1.0 的单块 AIV 直调，Host 分段申报 workspace，Kernel 独立选择使用分支。此处的 512 字节前缀、128 字节 accumulator 和尾守卫是本次自定义测试的布局。路线为 `recommended_fastpath`，先用同一输入逐项核对申报与需求。

## 判别方法

1. 确认每段的起始偏移、元素数和元素大小。有 bias 时，本例需要 `512 + 32 * sizeof(float) = 640` 字节。无 bias 时，512 字节已经足够。
2. 将 Host 声明随同 dtype、bias 传给核。测试使用固定 704 字节物理分配，其中前 640 字节可用，最后 64 字节作为独立尾守卫。设备先比较 `required <= declared && declared <= kCapacity`，不满足就记录状态并返回。满足时才取得对应段的地址并写入。
3. 单独改变 Host 的条件，重新构建并重跑同一输入。同步后比较设备记录、完整 arena（包含守卫）以及独立的输出张量。

本次人为注入的错误调用条件及其修复如下。

```diff
-const bool reserveAccumulator = hasBias && !fp16;
+const bool reserveAccumulator = hasBias;
 const uint32_t declared = kPrefix + (reserveAccumulator?kAccBytes:0);
```

## 验证信号

正常、注入、修复三个版本在同一设备执行真实 FP16/BF16 运算，表中三项按这一顺序排列。每组均回读 32 个 FP32 输出、704 字节 arena 和预检字段。

| 输入 | 三版声明字节 | Kernel 需求字节 | 三版预检 | 三版 accumulator 写入字节 |
| --- | --- | ---: | --- | --- |
| FP16，有 bias | 640 / 512 / 640 | 640 | 通过 / 拒绝 / 通过 | 128 / 0 / 128 |
| FP16，无 bias | 512 / 512 / 512 | 512 | 均通过 | 0 / 0 / 0 |
| BF16，有 bias | 640 / 640 / 640 | 640 | 均通过 | 128 / 128 / 128 |
| BF16，无 bias | 512 / 512 / 512 | 512 | 均通过 | 0 / 0 / 0 |

- FP16 有 bias 的错误版本读回 `declared=512 required=640 accepted=0 issued_bytes=0`，全部 704 字节仍为初始 A5，32 个输出均为初值 −1。正常及修复版的偏移 [512,640) 存放 FP32 的 1 到 32，最终输出从 3 到 65，逐元素符合 x+b。（来源平台：Ascend950DT；证据等级：tool_observed）
- 四种组合、三个版本的 [640,704) 守卫均保持 A5。注入前后的数字差异恰好限于 FP16 有 bias 一格。（来源平台：Ascend950DT；证据等级：tool_observed）

## 失效边界

这个试验证实 Host 申报比设备需求少 128 字节，也验证了修复后安全的写入范围。错误版本在设备预检处返回，未发生超出宣称范围或实际分配的访问。要判断其他算子是否已经发生越界，需要那一次发射的地址范围和实际写入证据；通过数、静态跨度和这个预检状态都无法单独回答。跨核切块、系统 workspace、算子框架分配器和多段复用需要按自己的布局另测。
