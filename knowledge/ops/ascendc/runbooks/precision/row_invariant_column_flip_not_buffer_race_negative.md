---
type: Runbook
title: V->MTE2 补同步不消除列不变翻转
description: 为复用 uf 作 exp 工作区的路径补上 V_MTE2 后，目标用例的翻转数完全不变，证明该竞态不是列不变翻转的原因。
tags:
- task.debugging
- topic.precision
- topic.data_movement
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T06:12:54Z'
platforms:
- 310b
---

# V->MTE2 补同步不消除列不变翻转

## 现象

11_DequantSwigluQuant 在 `mode1` 上出现“同一列在每一行都翻转 ±1”的失配形态（25 列 × 全部行，每行 24~25 个，`scale` 逐位一致）。当时已经修过一个**真实的** V→MTE2 竞态（Init 的 bias 两半复用 scratch），于是自然怀疑同型原因：

- 软件 exp 把 `uf` 借作 V 侧工作缓冲；
- 之后 up 半的 `DataCopy`（MTE2）写 `uf`；
- 中间没有等 V 读完。

于是加同步并用同一用例复测。

## 适用场景

- 工程形态：软件 exp / 多临时量算法把某个“稍后才装载”的 N 级缓冲借作 V 工作区；随后用 MTE2 覆盖该缓冲。
- API 路径：`Cast/Add/Mul`(V) 读 `uf` → `DataCopy`(MTE2) 写 `uf`。
- 已验证平台：310B（Ascend310B1）+ CANN 8.5.1。
- 粒度：ProcessChunk 中 gate 激活与 up 装载之间的缓冲复用。
- 路线优先级：safety_fallback（同步本身应保留，但不能指望它修这个用例）。

## 根因（本卡为负结果，不是修复）

补齐 `V_MTE2` 后，目标用例的失配数**逐位不变**（3640 → 3640），行/列形态也不变。说明：

- 该竞态要么没有实际发生（调度上足够松），要么即使发生也被后续的同值/可忽略误差掩盖；
- “行不变列”形态不是共享缓冲被覆盖的特征，而是输入契约与 ulp 级 `out` 差异的叠加（随后用 raw-JSON dtype 复测，目标用例在该契约下 matched 0.9910，达到验收线）。

因此这张卡记录的是**一次被证伪的归因**，不是修复配方；同步仍然保留，因为它是跨 pipe 复用的正确写法（方向依赖必须完整），但它不改变该用例的计数。

## 解决配方

尝试的改动（保留在 kernel 中，作为正确性防御，但不是本用例的修复）：

```cpp
// ---- up half (loaded only now, so `uf` could be reused above).
// ExpF32 used uf as a V work buffer: wait for V to finish reading it
// before the MTE2 DataCopy overwrites it (otherwise row-invariant
// column corruption -> json-24 systematic ±1 flips).
SyncVToMte2();
LocalTensor<int32_t> ui = inU_.AllocTensor<int32_t>();
```

## 设计决策

- 保留同步：即使本用例不是它造成的，V 工作区被 MTE2 覆盖前必须等 V 读完，这是 pipe 方向语义，不应因一次计数不变就删除。
- 归因流程改为“先补同步并复测计数；计数不变就撤销该假设”，用计数而不是形态做判据。

## 系统信息

- 平台：310B / Ascend310B1（dav-m300 / DAV_3002）。
- CANN：8.5.1；bisheng，C++17。
- 用例：mode1、fp32、int8 动态量化。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 假设阶段的形态：25 列在全部行翻转，每行 24~25 个，列号逐行一致；golden `v` 距 `.5` 边界 3.8e-6~0.031。来源平台：310b；证据等级：tool_observed。
- 补 `SyncVToMte2()`（up 装载前）并重建后：目标用例失配 3640/252928、matched 0.985609、max|Δ|=1，与修改前完全相同。来源平台：310b；证据等级：tool_observed。
- 同批静态+bias 用例已被另一处同步修复为 0 mismatch，说明“加同步”这个手段本身有效，只是不适用于本用例。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 不能由此推出“V→MTE2 竞态无害”；在数据更大、调度更紧的用例上它仍可能复现。本卡只否定“它是该 mode1 列不变翻转的原因”。
- 行不变列的形态也可能来自输入广播（同一列在所有行共享 `quant_scale`/`weight_scale`），排查时应先打印列的输入与中间值，而不是先补同步。
- 未决项：没有用注入延迟/关同步的方式强制放大该竞态，因此无法证明它在本用例上“从未发生”。

## 坏实践

- 看到“行不变列”就归因共享缓冲竞态；行不变更常见的来源是列级广播参数（per-column scale/weight）+ 行级归一化。
- 补了同步后不复测计数，直接写进报告当根因。

