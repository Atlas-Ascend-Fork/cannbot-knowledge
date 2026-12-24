---
type: Runbook
title: 进程卡住官方诊断案例集
description: 收录 oam-tools 固定提交的七条 HIGH 置信度进程卡住案例：SQ/CQ 资源耗尽且解绑失败、fixed-rank RDMA 建链无超时、AIV 模式多通信域并行违反约束、数据加载死循环残留进程、MoXing 单文件并发下载挂死、AICPU 算子超时被杀、通信算子下发不一致。按关键日志特征匹配同类问题，根因与处置方向以案例原文为准。
tags: [task.lookup, task.debugging, topic.data_movement.communication.collective_communication]
status: stable
sources:
  - resource: https://gitcode.com/cann/oam-tools/blob/dc94911e08b90f213c1e347d4b2a3bfa50693c67/skills/tool-fault-diagnosis/eval-skill/references/cases-hang.md
    role: primary
created_at: "2026-12-23T06:41:00Z"
updated_at: "2026-12-24T08:02:00Z"
platforms: ["950", a3, a2]
aliases: [CASE-HANG-001, CASE-HANG-002, CASE-HANG-003, CASE-HANG-004, CASE-HANG-005, CASE-HANG-006, CASE-HANG-007, E10002, vector core timeout, EZ9903, HCCL_OP_EXPANSION_MODE, copy_parallel]
---

# 进程卡住官方诊断案例集

本卡收录 oam-tools 故障诊断案例库中已转正（HIGH 置信度）的进程卡住案例，用于在同类超时/卡死出现时按关键日志特征比对确认是否同一问题；候选案例（未补证）不参与匹配。案例正文含完整日志原文、排查路径与验证状态，本卡只保留判读所需的现象、首错特征、根因与处置方向。

## 案例索引

| 案例 | 现象 | 关键特征 | 根因方向 |
| --- | --- | --- | --- |
| CASE-HANG-001 | 通道分配失败、模型流解绑失败后进程卡住 | 高并发下 SQ/CQ 分配失败 + 解绑运行中的 SQ 失败 | SQ/CQ 资源耗尽且维护流程解绑失败 |
| CASE-HANG-002 | SHMEM RDMA 算子建链阶段无响应 | 设备/内存/Barrier 均成功，固定在 `begin wait connections` 无后续 | fixed-rank RDMA 建链等待未设 timeout |
| CASE-HANG-003 | A3 SuperPoD AllGather AIV timeout | `vector core timeout` + `has aiv group count[2]` + HCCL_OP_EXPANSION_MODE=AIV | AIV 模式多通信域并行违反使用约束 |
| CASE-HANG-004 | 95 卡 EZ9903 超时、1 卡残留占显存致重启失败 | E30001 残留进程 + py-spy 栈停在数据增强死循环 | 业务代码死循环致 DataLoader 残留 |
| CASE-HANG-005 | 144 卡业务 event wait 全量超时 | `begin download dataset` 无对应 succeed 打印 + copy_parallel | MoXing 并发下载单大文件挂死 |
| CASE-HANG-006 | EL9999/HDC ret(25) 多卡报错 | 首错为 GridSampler3DGrad HandleTaskTimeOut，早于衍生错误 | AICPU 算子执行超时被 tsdaemon 杀进程 |
| CASE-HANG-007 | 40 卡作业 E10002 Notify 等待超时 | HCCL CheckChannelParam/CreateChannels 失败 + worker0 数据量/类型不一致 | 通信算子下发不一致致参数校验失败 |

## 判读要点

### CASE-HANG-001 SQ/CQ 资源耗尽

高并发下通道分配失败后，维护流程解绑仍在运行的 SQ 失败，资源无法释放、新分配持续失败直至卡死。处置方向是控制并发与 stream 数使 SQ/CQ 需求不超上限，且资源不足时等待完成而不是回收运行中的资源。

### CASE-HANG-002 建链等待无超时

设备初始化、内存注册、组同步全部成功，故障收敛在固定 rank QP 的连接等待且没有后续日志。处置方向是为建链设置有效可配置的超时，超时时记录远端 IP/端口/rank 与错误码并返回失败，避免无期限阻塞。

### CASE-HANG-003 AIV 多通信域并行

首错 `vector core timeout` 落在 aiv_all_gather 算子时，先查 HCCL 的 `has aiv group count` 提示与环境变量 HCCL_OP_EXPANSION_MODE：AIV 展开模式不支持多通信域并行。属环境配置问题，规避为切换回 AI_CPU 模式。

### CASE-HANG-004 数据加载死循环

个别卡未报错但显存被占、重启报 E30001 时，用 ps 找父进程为 1 的残留进程，py-spy dump 确认死循环位置。业务代码修复后清理残留进程再拉起；HCCL 初始化失败须先排查残留占用。

### CASE-HANG-005 单文件并发下载挂死

训练日志 `begin download dataset` 与 `Dataset download succeed` 不成对时定界到数据下载；MoXing `copy_parallel` 适用于文件夹、单大文件应使用 `copy`。升级 MoXing 并纠正用法后复测。

### CASE-HANG-006 AICPU 算子超时被杀

先按时间戳找最早的算子执行日志：`HandleTaskTimeOut` 早于 EL9999/HDC 报错即可把衍生错误降级为传播表现。AICPU 算子必然超时的场景换替代实现或优化执行时间，避免 tsdaemon 杀 aicpu-sd 进程。

### CASE-HANG-007 通信算子下发不一致

训练日志以完整消息 `E10002: The wait execution of the Notify register times out` 报出 Notify 等待超时时，先定位首个异常 rank，对比各 rank 通信算子下发记录；worker0 的数据量或数据类型与其他 rank 不一致会致 HCCL 参数校验失败、其余 rank 等待超时。修复为保证同通信域内下发一致。与 [CANN 错误码规则](../../rulebooks/errcode.md) 的口径统一：公开错误码目录中 E10002 为 GE 输入 shape 方向，通信超时的常规入口是 EI0002；本案例的 E10002 按完整消息与 HCCL 参数校验特征（CheckChannelParam/CreateChannels 失败、worker0 数据量/类型不一致）匹配，不能仅凭错误码归模块。

## 失效边界

- 案例根因与验证状态以来源案例原文为准；现场型号、版本与案例不一致时按原文标记待核实，不直接套用结论。
- 各案例芯片以来源原文为准：CASE-HANG-002 为 A2，CASE-HANG-004 为 910B3、CASE-HANG-005 为 910A，其余未标注；910A/910B3 不在 frontmatter `platforms`（950/a3/a2）声明范围内，判读方法通用、超时阈值与配置项需按现场核对，勿将早期平台案例结论直接外推到 950/a3/a2。
- 案例匹配只按关键日志特征比对；特征不吻合时回到 [进程卡住与通信超时诊断](hang.md) 的依赖图与分诊，不强行归类。

## 与相邻卡的分工

- [进程卡住与通信超时诊断](hang.md)：同一操作依赖图与等待传播分析。
- [OOM 官方诊断案例集](oom_cases.md)：E10002 之外的资源耗尽类案例。
- [CANN 错误码规则](../../rulebooks/errcode.md)：E10002/EZ9903/EL9999 的错误码体系。
