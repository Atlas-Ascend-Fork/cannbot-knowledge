---
type: Runbook
title: "RegBase VF 漏算或越界时核对运行时长度、GetVecLen 与尾部掩码"
description: "Ascend950PR 的两组对照覆盖固定 inner 引起的漏算，以及 half 沿用 fp32 步长的区外写入；按 GetVecLen()/sizeof(T) 换算 lane 数，用尾部掩码和哨兵核对实际写入范围。"
tags: [task.debugging, topic.implementation.masking, topic.data_movement, topic.memory, topic.compilation]
status: stable
sources:
  - resource: https://gitcode.com/cann/cannbot-skills/blob/bb96c9c595c7a8e96745d365291769dc48319c22/plugins-community/ascendc-port-orchestrator/kb/okf/runbooks/field-notes/build/ec-76-a-vec-scope-regbase-vf-that-hardcodes-its-element.md
    role: primary
created_at: "2026-07-09T16:00:00Z"
updated_at: "2026-11-30T02:33:56Z"
platforms: ["950"]
aliases: ["EC-76", "__VEC_SCOPE__"]
---

# RegBase VF 漏算或越界时核对运行时长度、GetVecLen 与尾部掩码

> 原 OKF v1 卡号：**EC-76**。
> 现象分类：build_failure；观测置信度：single_run（单次观测）。
> 触发信号：
> - applies_to: soc=Ascend950PR; cann=9.1.T500; bisheng=AIV; op_class=all

## 固定 inner 的复现条件

- 适用技术与问题域：AscendC 编译/构建问题（现象分类：build_failure）。
- 适用平台：Ascend 950 系列；本卡为单次观测沉淀（single_run），按卡内声明范围消费。

`applies_to: soc=Ascend950PR; cann=9.1.T500; bisheng=AIV; op_class=all`

A regbase MicroAPI VF that processes a `[outer, inner]` chunk must compute its loop/tile count from the **runtime** inner dim, not a value that happened to equal the inner dim on the shape it was first written for. A VF written for a fixed `inner=16` and coded as `ntFull = ceil(outer*16 / VL)` only covers the first 16 inner-lanes; for `inner>16` the upper `outer*(inner-16)` elements are NEVER written → the consumer reads uninitialized UB → garbage output. The bug is **masked whenever runtime inner == the hardcoded constant** (e.g. the original `dstate=16` customer), so it ships silently and only surfaces when a later caller uses a larger inner dim.

**Concrete anchor** (selective_scan fwd regbase build/prodC VFs): `uint16_t ntFull = (uint16_t)((cl * N + VLf - 1) / VLf);` — `N` is the runtime `dstate`, NOT a literal `16`. Tail over-process (when `cl*N` is not a multiple of VL=64) only touches the +64 buffer padding → identical semantics.

**Evidence**: selective_scan fwd-SIMD (2026-06-24, PR #52). `cl*16` → N=32 upper half garbage; `cl*N` → N∈{8,16,24,32,48,64} all 0-wrong at dtype floor. N=16 (customer) was correct either way (16==N).

**Other instances (predicted)**: any regbase/MicroAPI VF parameterized over a runtime inner/state/head dim — attention head-dim VFs, normalization feature-dim VFs, any `[L, D]` chunk VF — where an early single-shape author bakes the first D as a literal.

## 更换 dtype 后的步长和掩码

Ascend950PR、CANN 9.1.0 上，设备回传 `AscendC::GetVecLen() = 256` **字节**。满掩码的一次连续写覆盖 64 个 fp32 或 128 个 half；把有效掩码缩到 8，只写 8 个元素。循环按 `GetVecLen()/sizeof(T)` 计算满寄存器的元素数，再按本次剩余有效元素生成 mask。该版本也可在编译期计算这一表达式。

在 128 个 half 的探针中，沿用 fp32 的步长 64 并满掩码写入，任务区内的 128 个结果全部正确，却在区外多写了 **64 个 half**。验证时给合法区尾部设置不同的哨兵，并同时检查输出和哨兵。

在上述 half 复测中，源尾部填 0xDEAD，目的保护区填 0xFBFF。回读任务区和保护区后，任务区内结果正确，保护区内出现 64 个源尾部标记。若两个区域填同一标记，该检查会漏报。

<!-- 迁移自 porter kb/target/ascendc/（EC-76，convert_family_to_okf.py，M1，整档忠实搬运）。confidence/severity/reproduce_count 未升格。 -->
