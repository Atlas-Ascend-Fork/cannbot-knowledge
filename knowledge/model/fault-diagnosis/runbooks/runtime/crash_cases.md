---
type: Runbook
title: 进程中断官方诊断案例集
description: 收录 oam-tools 固定提交的两条 HIGH 置信度进程中断案例：stream 下发线程与创建线程 context 不一致致 EE9999、模型评价指标 dtype 跨节点不一致致 H2D 阻塞全量超时。按关键日志特征匹配同类问题，根因与处置方向以案例原文为准。
tags: [task.lookup, task.debugging, topic.implementation.debugging]
status: stable
sources:
  - resource: https://gitcode.com/cann/oam-tools/blob/dc94911e08b90f213c1e347d4b2a3bfa50693c67/skills/tool-fault-diagnosis/eval-skill/references/cases-crash.md
    role: primary
created_at: "2026-12-23T06:41:00Z"
updated_at: "2026-12-23T06:41:00Z"
platforms: ["950", a3, a2]
aliases: [CASE-EXIT-001, CASE-EXIT-002, EE9999, stream is not in current ctx, notify wait timeout, dtype 不一致, H2D 阻塞]
---

# 进程中断官方诊断案例集

本卡收录 oam-tools 故障诊断案例库中已转正（HIGH 置信度）的进程中断案例，用于在同类中断出现时按关键日志特征比对确认是否同一问题；候选案例（未补证）不参与匹配。案例正文含完整日志原文、排查路径与验证状态，本卡只保留判读所需的现象、首错特征、根因与处置方向。

## 案例索引

| 案例 | 现象 | 关键特征 | 根因方向 |
| --- | --- | --- | --- |
| CASE-EXIT-001 | 训练一段时间后 EE9999，Get stream id failed | `Get stream id failed, stream is not in current ctx` + 后续 notify wait 超时与 AllGather 报错 | stream 任务下发线程 context 与创建时不一致 |
| CASE-EXIT-002 | 30 节点每轮推理后卡住、两小时全量超时 | 主线程卡在 all_reduce 前 H2D，修复将 val/sum/count 统一为 double | 指标 dtype 跨节点不一致致 H2D 阻塞 |

## 判读要点

### CASE-EXIT-001 stream context 不一致

训练稳定运行一段时间后才出现 EE9999 "stream is not in current ctx"，典型场景是跨线程使用 stream 或线程内 context 被重置。排查业务代码中 rtSetDevice、rtCtxCreate 与 rtCtxSetCurrent 的调用位置，确保 stream 创建与任务下发处于同一有效 context；增加归属日志复跑确认。

### CASE-EXIT-002 dtype 跨节点不一致

推理完成后卡在 all_reduce 前的 Host 到 Device 拷贝、结果保存正常、部分节点数可复现部分不可复现时，核对各节点指标张量的数据类型定义。统一 dtype（如全部 `.double()`）后按原场景复测确认首错消失。

## 失效边界

- 案例根因与验证状态以来源案例原文为准；现场版本与案例不一致时按原文标记待核实，不直接套用结论。
- 两条案例的中断表现都伴随超时传播，先按首报错与堆栈定位真实首因，再把超时归类为下游结果。
- 案例匹配只按关键日志特征比对；特征不吻合时回到 [进程中断诊断](crash.md) 的信号与退出链，不强行归类。

## 与相邻卡的分工

- [进程中断诊断](crash.md)：信号、退出码、subProcPid 与 Stackcore 的中断事实链。
- [进程卡住官方诊断案例集](hang_cases.md)：超时类案例的依赖图判读。
