---
type: Runbook
title: OOM 官方诊断案例集
description: 收录 oam-tools 固定提交的三条 HIGH 置信度 OOM 案例：NPU 内存耗尽致 RoCE QP 分配失败、Host 可用内存不足致 AOE 调优失败、NUMA Normal zone 水位耗尽致 SVM 映射失败。按关键日志特征与首错码匹配同类问题，根因与处置方向以案例原文为准。
tags: [task.lookup, task.debugging, topic.memory]
status: stable
sources:
  - resource: https://gitcode.com/cann/oam-tools/blob/dc94911e08b90f213c1e347d4b2a3bfa50693c67/skills/tool-fault-diagnosis/eval-skill/references/cases-oom.md
    role: primary
created_at: "2026-12-23T06:41:00Z"
updated_at: "2026-12-24T08:02:00Z"
platforms: ["950", a3, a2]
aliases: [CASE-OOM-001, CASE-OOM-002, CASE-OOM-003, EI0011, WG00000, "207001", "103901", RoCE QP 分配失败, SVM 映射失败, page allocation failure]
---

# OOM 官方诊断案例集

本卡收录 oam-tools 故障诊断案例库中已转正（HIGH 置信度）的 OOM 案例，用于在同类现象出现时按关键日志特征比对确认是否同一问题；候选案例（未补证）不参与匹配。案例正文含完整日志原文、排查路径与验证状态，本卡只保留判读所需的现象、首错特征、根因与处置方向。

## 案例索引

| 案例 | 现象 | 关键特征 | 根因方向 |
| --- | --- | --- | --- |
| CASE-OOM-001 | 跨节点压测 HIXL 建链超时（等待 10000 ms） | 对端 `EI0011` NPU 内存分配失败 + `Failed to allocate resource qp` + 本端 103901 建链超时 | Device NPU 内存耗尽，QP 申请失败致建链超时 |
| CASE-OOM-002 | AOE 调优完成后内存检查失败、进程 Bus error 退出 | `Resource_Error_Insufficient_Host_Memory(WG00000)` 内存检查失败 | Host 可用内存低于工具 32GB 要求 |
| CASE-OOM-003 | vLLM Event 创建失败 207001 后服务崩溃 | `svm_smm_remote_map` ret=6 + Node 40 free 低于 min 水位 + system OOM | NUMA Normal zone 水位耗尽致 SVM 映射失败 |

## 判读要点

### CASE-OOM-001 NPU OOM 致 RoCE QP 分配失败

本端只见 HIXL 连接超时和 RaSocket 接收失败时，须回查对端日志确认 QP 分配在 EI0011 失败；双端故障对象与时间线咬合后，超时是内存耗尽的下游结果。被什么占满需现场确认。规避为清理无关占用释放 Device 内存；长期下调推理批处理 token 数、KV Cache 规模或建链数量，重试前确认 QP 资源可用。

### CASE-OOM-002 Host 可用内存不足致 AOE 调优失败

首错为 WG00000 Host 内存检查失败；df 显示的磁盘剩余（169G）不能替代内存口径。Bus error 发生在内存检查失败之后，是次生退出表现，不作为首因。处置为释放 Host 内存或迁移到不低于 32GB 的主机，并建立调优前的内存预算与监控。

### CASE-OOM-003 NUMA zone 水位耗尽致 SVM 映射失败

错误链为 `AclrtCreateEventWithFlag` 207001 ← `svm_smm_remote_map` ret=6 ← Node 40 `page allocation failure`（free 1040kB 低于 min 水位 3284kB、all_unreclaimable）。不能定为单纯 NPU 显存不足。长期将业务与 OS 内核按 NUMA zone 隔离（zone 调整为 Movable）、重启后确认 device 业务独占对应 Node。

## 失效边界

- 案例根因与验证状态以来源案例原文为准；现场型号、版本与案例不一致时按原文标记待核实，不直接套用结论。
- 各案例芯片以来源原文为准：CASE-OOM-001 为 A3，CASE-OOM-002 为 310B，CASE-OOM-003 为 A5；310B 与 A5 不在 frontmatter `platforms`（950/a3/a2）声明范围内，判读方法通用、数值与阈值需按现场核对，勿将早期/其他平台案例结论直接外推到 950/a3/a2。
- 案例匹配只按关键日志特征与首错码比对；特征不吻合时回到 [OOM 诊断](oom.md) 的分诊机制，不强行归类。

## 与相邻卡的分工

- [OOM 诊断](oom.md)：容量分诊机制与证据链。
- [CANN 错误码规则](../../rulebooks/errcode.md)：EI0011/WG00000/EL0004 的错误码体系。
- [UB 灵衢链路故障诊断](ub_fault.md)：EI0011 引发 QP 分配失败后的链路侧判读。
