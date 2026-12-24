---
type: Runbook
title: Coredump 诊断
description: 区分 Host Linux core、Host tracer Stackcore 与 Device Stackcore，核对生成、保存、导出和清理链路后解析符号与调用栈，并解释 HDC、CQE 与清理信号作为伴随证据的边界。
tags: [task.debugging, topic.implementation.debugging, topic.implementation.error_handling]
status: stable
sources:
  - resource: https://gitcode.com/cann/oam-tools/blob/10d6f2e0695ba1444071a865fb7562fa7520b785/skills/tool-fault-diagnosis/eval-skill/references/coredump-reference.md
    role: primary
created_at: "2026-12-19T08:35:00Z"
updated_at: "2026-12-19T08:35:00Z"
platforms: ["950", a3, a2]
aliases: [coredump, core, stackcore, core_pattern, subProcPid]
---

# Coredump 诊断

## 触发与材料

入口是 Segmentation fault、Aborted、native 信号、明确退出记录或 core/Stackcore 产物。先区分三类来源：Host Linux core、Host tracer Stackcore、Device Stackcore；不能因名称都含 core 就使用同一套配置和解析方法。

按同一作业、PID/rank/Device、任务和时间窗关联材料。Device 导出可先在 slog/dev-os-*/debug/device-os/ 查组件与 subProcPid，再到 stackcore/dev-os-*/ 匹配文件。PID 可复用，必须同时核对时间与设备；文件存在只证明已有产物，不证明根因已定位。

## 保存条件核对

没有 core 文件不能直接反推未开启开关。逐项核对：

| 核对项 | 边界 |
| --- | --- |
| dumpable 与权限 | 核对故障进程实际状态；suid_dumpable 只针对受保护进程 |
| core_pattern 直接文件模式 | 模板、目录权限、命名、文件/空间限制和写入失败 |
| core_pattern 管道模式 | 以管道符开头时核对处理器保存位置、过滤、限额和失败记录 |
| 故障进程 RLIMIT | 读取实际进程或服务限制，不能用当前终端 ulimit 代替 |
| 信号与转储条件 | SIGKILL 不生成信号 core；其他材料仍可支持退出诊断 |
| tracer/Device 配置 | 按真实来源核对，不套 Host Linux 配置 |
| 收集覆盖 | namespace、路径、导出范围、清理和保留记录；未收集不等于未生成 |

## 离线解析

符号、exe/so、core 的架构、版本、build-id 和加载映射匹配后，再解释故障线程、PC、寄存器和调用链。栈中问号可能来自符号缺失、错误配对、优化或栈损坏；工具解析失败本身不是业务故障原因。

部分版本 Device 组件库可从 OPP 或驱动包中查找，这只是线索，不保证适用于所有产品。二进制 core 按字节保留，不通过终端文本复制；生产运行库不能替换成调试库。

## 通信伴随信号

| 信号 | 判读 |
| --- | --- |
| E39999 | 读具体详情并关联 Device 进程异常；单码不确认 core |
| HDC send/recv error 25、-25、session closed | 会话关闭线索；正常销毁、取消、外部终止和异常都需比较 |
| Server destroy success | server 销毁记录，不证明谁先关闭 |
| GEfinalize / GEFinalize / Destructor | 清理线索，不等于退出原因 |
| error cqe status 0x15、cqe error status[12] | 按版本解码并关联端点、QP、连接与操作；不同层状态不能混为一个定义 |

沿 localIP/remoteIP、rank 与连接映射查对端。对端先失去推进能力时追其退出原因；Destructor 早于本端 CQE 只是清理顺序线索，不排除网络异常。

## 机制索引

| 方向 | 证据 |
| --- | --- |
| CD001 Device/AICPU 中断 | 匹配进程异常、信号或 Stackcore |
| CD002 HDC 关闭伴随异常 | 会话、任务与真实活动/退出记录 |
| CD003 对端退出传播 | 实际退出、依赖、可用时序和退出原因 |
| CD004 丢包或交换机候选 | 匹配路径的计数、告警或诊断 |
| CD005 TDT 相关中断 | 组件、subProcPid、时间窗、core 与版本匹配 |
| CD006 core 缺失 | 生成、保存、导出、清理链路的实际记录 |
| CD007 心跳或链路候选 | 端点、链路、同次操作状态与业务进展 |

## 处置与验证

当前栈只定位直接执行点；责任组件还需参数、生命周期或上游写入证据。没有 core、部分符号或对端日志时，交付已证实事实、候选和缺口。修复与回归未执行时只写计划，不能宣称解决。

## 失效边界

- 本卡只离线分析已有材料，不修改转储配置、附加进程或重新触发崩溃。
- 网络检测通过只覆盖所测路径；CQE 或心跳失败自身不能补齐未测链路。
- 低层签名与已知问题必须绑定同一设备、版本和时间窗，不用相似案例替代证据。

## 与相邻卡的分工

- [进程中断诊断](crash.md)：中断事实、首错关联与责任边界。
- [asys 设备维测手册](../../../../tools/concepts/asys.md)：core、Stackcore、UB 等材料解析。
- [CANN 日志规则](../../rulebooks/log.md)：日志路径与时间校准。
