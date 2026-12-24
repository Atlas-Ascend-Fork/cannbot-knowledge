---
type: Runbook
title: UB 官方诊断案例集
description: 收录 oam-tools 固定提交的四条 HIGH 置信度 UB（灵衢）案例：传输前内存未注册报 103900、链路 CQE 错误致 notify wait 失败、UBX 单平面下电后建链无容错、NDR 注册内存未按 4KB 对齐失败。按关键日志特征与首错码匹配同类问题，根因与处置方向以案例原文为准。
tags: [task.lookup, task.debugging, topic.data_movement.communication.collective_communication]
status: stable
sources:
  - resource: https://gitcode.com/cann/oam-tools/blob/dc94911e08b90f213c1e347d4b2a3bfa50693c67/skills/tool-fault-diagnosis/eval-skill/references/cases-ub.md
    role: primary
created_at: "2026-12-23T06:41:00Z"
updated_at: "2026-12-23T06:41:00Z"
platforms: ["950", a3]
aliases: [CASE-UB-001, CASE-UB-002, CASE-UB-003, CASE-UB-004, "103900", E19999, rtCqErrorCode 196610, ub port link down, NIXL_ERR_BACKEND, 4KB 对齐]
---

# UB 官方诊断案例集

本卡收录 oam-tools 故障诊断案例库中已转正（HIGH 置信度）的 UB（灵衢）案例，用于在同类现象出现时按关键日志特征比对确认是否同一问题；候选案例（未补证）不参与匹配。案例正文含完整日志原文、排查路径与验证状态，本卡只保留判读所需的现象、首错特征、根因与处置方向。

## 案例索引

| 案例 | 现象 | 关键特征 | 根因方向 |
| --- | --- | --- | --- |
| CASE-UB-001 | mooncake store put/get 用例传输失败、重跑必现 | `ClassifyTransfers: ErrorNo: 103900 [HIXL] Local memory range does not register before connection`，上抛 E19999 | 本端内存区间连接前未注册，注册路径缺陷 |
| CASE-UB-002 | 通信用例失败、进程 Inner Error 退出 | crimer rank status[CQE ERROR] + notify wait errType=0x20 + `TASK_UB_INLINE_WRITE` 失败，rtCqErrorCode 196610（0x30002） | UB 链路 CQE 错误 |
| CASE-UB-003 | UBX 下电单子卡后 16p 业务拉起失败 | `ub port link down`（ras_code 0x81b18603）+ 16 个 P6 down + 建链 wall-clock timeout | 单网络平面不可用，建链无容错 |
| CASE-UB-004 | NIXL/Mooncake 注册 device 显存失败 | `NIXL_ERR_BACKEND` + `Failed to register memory: Invalid argument [22]` + svm pma 4KB 对齐报错 | 注册内存未按 NDR 要求 4KB 对齐 |

## 判读要点

### CASE-UB-001 传输前内存未注册

全程只有 103900 从 `ub_client_handler` 到 `hixl_engine` 两层同码上抛，组件边界清晰，无需扩散到网络/链路排查；E19999 是上抛形态不是根因码，断连是失败后的清理动作。mooncake / KVCache 类走 UB 协议的 put-get 模式出现同签名时优先核对内存注册时序。

### CASE-UB-002 链路 CQE 错误

「CQE ERROR 检测 + notify wait 失败 + UB inline write 失败」三段证据同指一条 UB 链路，两次独立执行复现同样错误即可缩界到链路/交换层；下游算子 Inner Error 与 core dump 是连锁表现。日志未唯一确定物理源卡时，硬件归属保持强推断而非结论。

### CASE-UB-003 单平面下电

ubctl/hccn_tool 与 device 侧 module UB 的 ras_code 一致指向端口 link down，随后 HCCL 建链等待对端超时。处置方向是部分端口/平面不可用时降级可用规模或走可用平面建链，而不是直接对远程 rank 超时后整体失败。

### CASE-UB-004 NDR 注册对齐

多个 Worker 同一时间窗于 `register_memory("VRAM")` 统一抛 NIXL_ERR_BACKEND，dmesg 按 `<python3>` 过滤噪声后由 svm pma 的「va/size 未按 npage_size=4096 对齐」缩界到内核 NDR 注册的 4KB 对齐校验。HDK 25.7.X 已修复该限制；规避可对齐分配或拆分注册区间。

## 失效边界

- 案例根因与验证状态以来源案例原文为准；现场型号、版本与案例不一致时按原文标记待核实，不直接套用结论。
- 案例匹配只按关键日志特征与首错码比对；特征不吻合时回到 [UB 灵衢链路故障诊断](ub_fault.md) 的分流与排查流程，不强行归类。

## 与相邻卡的分工

- [UB 灵衢链路故障诊断](ub_fault.md)：分流、排查流程与 EI0018 传输等待判读。
- [UB RAS 的故障三分类与两条上报通路](../../../../common/platforms/concepts/ub_ras_fault_classes_and_reporting_paths.md)：ras_code 对应的故障影响面分级与上报路径。
- [进程卡住与通信超时诊断](hang.md)：仅有 notify wait 超时而无 UB 证据时先按超时流判读。
- [CANN 错误码规则](../../rulebooks/errcode.md)：E19999 等内部码与首错回溯纪律。
